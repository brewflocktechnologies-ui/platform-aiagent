"""Sets RAGFlow up without its web pages. Run by `tasks.py knowledge-up` inside the agent's image, where
the appliance and the model gateway are reachable. Safe to run again: it makes what is missing.

1. one account for the service (created through the admin API; registration from outside is not used);
2. its model provider: our model gateway, as an OpenAI-compatible endpoint, with one embedding model;
3. that embedding model as the account's default;
4. an API key, printed as the only line on standard output, when none is held or the one held is refused.

RAGFlow wants passwords encrypted with a public key that ships in its image (and so does its private key:
this is the vendor's sign-in format, not protection).
"""

import base64
import os
import sys

import httpx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import padding

EMAIL = "agent@platform.example"
# The instance is named after its model: an appliance set up for an earlier model keeps that instance, unused
PROVIDER, INSTANCE, EMBEDDING = "OpenAI-API-Compatible", "gateway-voyage-4", "voyage-4"
KEY = serialization.load_pem_public_key(os.environ["RAGFLOW_PUBLIC_PEM"].encode())


def sealed(password: str) -> str:
    return base64.b64encode(KEY.encrypt(base64.b64encode(password.encode()), padding.PKCS1v15())).decode()  # type: ignore[union-attr]


def ok(step: str, response: httpx.Response, allow: tuple[str, ...] = ()) -> dict:  # type: ignore[type-arg]
    body = response.json() if response.headers.get("content-type", "").startswith("application/json") else {}
    message = str(body.get("message", ""))
    failed = response.status_code != 200 or body.get("code") != 0
    if failed and not any(word in message.lower() for word in allow):
        sys.exit(f"{step}: status {response.status_code}, {message[:200]}")
    print(f"{step}: {'ok' if body.get('code') == 0 else 'already there'}", file=sys.stderr)
    return body


admin = httpx.Client(base_url="http://ragflow:9381/api/v1/admin", timeout=30)
login = admin.post(
    "/login", json={"email": "admin@ragflow.io", "password": sealed(os.environ["ADMIN_DEFAULT_PASSWORD"])}
)
ok("administrator signs in", login)
admin.headers["Authorization"] = login.headers["Authorization"]
mine = sealed(os.environ["RAGFLOW_ACCOUNT_PASSWORD"])
ok(
    "service account",
    admin.post("/users", json={"username": EMAIL, "password": mine, "role": "user"}),
    ("exist",),
)

api = httpx.Client(base_url="http://ragflow:9380/api/v1", timeout=60)
login = api.post("/auth/login", json={"email": EMAIL, "password": mine})
ok("service account signs in", login)
api.headers["Authorization"] = login.headers["Authorization"]

ok("model provider", api.put("/providers", json={"provider_name": PROVIDER}), ("exist", "already"))
instances = ok("its instances", api.get(f"/providers/{PROVIDER}/instances")).get("data") or []
if not any(i.get("instance_name") == INSTANCE for i in instances):
    gateway = {
        "instance_name": INSTANCE,
        "api_key": os.environ["MODEL_GATEWAY_KEY"],
        "base_url": os.environ["MODEL_GATEWAY_URL"] + "/v1",
        "model_info": [{"model_name": EMBEDDING, "model_type": ["embedding"], "max_tokens": 2048}],
    }
    ok("the gateway as its endpoint", api.post(f"/providers/{PROVIDER}/instances", json=gateway))
default = {
    "model_provider": PROVIDER,
    "model_instance": INSTANCE,
    "model_name": EMBEDDING,
    "model_type": "embedding",
}
ok("default embedding model", api.patch("/models/default", json=default))
# A key is made when there is none, and when the one we hold no longer works: the appliance keeps its keys
# in its own stores, so a wiped volume leaves a key in .env that nothing will accept again.
held = os.environ.get("RAGFLOW_API_KEY", "")
works = (
    bool(held)
    and httpx.get(
        "http://ragflow:9380/api/v1/datasets",
        headers={"Authorization": f"Bearer {held}"},
        params={"page_size": 1},
        timeout=30,
    ).status_code
    == 200
)
print(f"the key we hold: {'works' if works else 'is missing or refused'}", file=sys.stderr)
if not works:
    print(ok("API key", api.post("/system/keys", json={}))["data"]["token"])
