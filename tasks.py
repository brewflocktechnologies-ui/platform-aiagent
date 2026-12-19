"""Developer commands: uv run tasks.py <command>. The database and the gateway belong to the platform
stack (INFRA/platform-infra); nothing here starts or migrates them."""

import base64
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path
from uuid import UUID

ROOT = Path(__file__).parent
PLATFORM = ROOT.parent.parent
PSQL = ["docker", "exec", "-i", "platform-db-local", "psql", "-U", "postgres", "-d", "platform", "-qAt"]
HOST = "http://agent.platform.localhost"
OPENAPI = "docs/api/openapi.json"
SMOKE_TENANT = "00000000-0000-4000-8000-5a0c5a0c5a0c"


def sh(*command: str, check: bool = True, stdin: str | None = None, quiet: bool = False) -> str:
    done = subprocess.run(command, cwd=ROOT, input=stdin, text=True, capture_output=quiet)
    if check and done.returncode:
        sys.exit(done.returncode)
    return (done.stdout or "").strip()


def env_file(path: Path) -> dict[str, str]:
    lines = path.read_text().splitlines() if path.exists() else []
    return dict(line.split("=", 1) for line in lines if "=" in line and not line.startswith("#"))


def sql(query: str) -> str:
    return sh(*PSQL, "-c", query, check=False, quiet=True)


def running(container: str) -> bool:
    return bool(sh("docker", "ps", "-q", "--filter", f"name=^{container}$", check=False, quiet=True))


def doctor() -> None:
    """What `up` needs, checked one by one."""
    checks = {
        "Docker is running": bool(sh("docker", "info", "--format", "{{.ID}}", check=False, quiet=True)),
        "platform stack is up (gateway and database containers)": running("platform-traefik")
        and running("platform-db-local"),
        "platform database answers": sql("SELECT 1") == "1",
        "schema agent is migrated (platform-db)": sql("SELECT to_regclass('agent.conversation')") != "",
        "login agent_app exists (tasks.py db-role)": sql(
            "SELECT 1 FROM pg_roles WHERE rolname = 'agent_app' AND rolcanlogin"
        )
        == "1",
        ".env has AGENT_DB_PASSWORD": bool(env_file(ROOT / ".env").get("AGENT_DB_PASSWORD")),
        "Keycloak is up (platform stack, identity)": running("platform-keycloak"),
    }
    for name, ok in checks.items():
        print(f"{'ok  ' if ok else 'FAIL'}  {name}")
    sys.exit(0 if all(checks.values()) else 1)


def db_role() -> None:
    """Creates or updates the login agent_app with platform-db's own roles.sql.

    ponytail: roles.sql also needs the two platform passwords, read here from platform-infra's .env and
    never printed. Goes away when platform-infra's db-roles job passes the agent password itself.
    """
    infra, mine = env_file(PLATFORM / "INFRA/platform-infra/.env"), env_file(ROOT / ".env")
    variables = {
        "app_password": infra["PLATFORM_APP_PASSWORD"],
        "migrator_password": infra["PLATFORM_MIGRATOR_PASSWORD"],
        "agent_password": mine["AGENT_DB_PASSWORD"],
    }
    sql = (PLATFORM / "DB/platform-db/deploy/ops/bootstrap/roles.sql").read_text()
    # Passed on stdin, not on a command line
    quoted = {name: value.replace("'", "''") for name, value in variables.items()}
    settings = "".join(f"\\set {name} '{value}'\n" for name, value in quoted.items())
    sh(*PSQL, "-v", "ON_ERROR_STOP=1", stdin=settings + sql)
    print("agent_app is ready")
    # The local Langfuse keeps its tables in its own database on the platform's server
    if password := mine.get("LANGFUSE_DB_PASSWORD"):
        vendor = (PLATFORM / "DB/platform-db/deploy/ops/bootstrap/vendor-databases.sql").read_text()
        quoted_password = password.replace("'", "''")
        sh(*PSQL, "-v", "ON_ERROR_STOP=1", stdin=f"\\set langfuse_password '{quoted_password}'\n" + vendor)
        print("database langfuse is ready")


def up() -> None:
    sh("docker", "compose", "up", "-d", "--build", "--wait")
    print(f"up: {HOST}")


def down() -> None:
    sh("docker", "compose", "down")


def logs() -> None:
    sh("docker", "compose", "logs", "-f", "--tail", "100")


def test() -> None:
    # The integration tests queue runs in the shared local database. A running service would take them and
    # answer them itself, so it is stopped for the duration and started again afterwards.
    was_up = running("platform-aiagent")
    if was_up:
        sh("docker", "compose", "stop", "agent-api", quiet=True)
    try:
        code = subprocess.run(["uv", "run", "pytest", "-q", *sys.argv[2:]], cwd=ROOT).returncode
    finally:
        if was_up:
            sh("docker", "compose", "start", "agent-api", quiet=True)
    sys.exit(code)


def check() -> None:
    """Every static gate. No check is skipped to pass."""
    sh("uv", "run", "ruff", "format", "--check", ".")
    sh("uv", "run", "ruff", "check", ".")
    sh("uv", "run", "mypy")
    sh("uv", "run", "lint-imports")
    sh("uv", "run", "pip-audit", "--skip-editable")
    sh("docker", "compose", "config", "--quiet")
    # The API contract: a change must be made on purpose, with `uv run tasks.py openapi`
    if openapi_now() != (ROOT / OPENAPI).read_text(encoding="utf-8"):
        sys.exit(f"{OPENAPI} differs from the code: review the change, then run `uv run tasks.py openapi`")


def openapi_now() -> str:
    code = (
        "import json; from tests.conftest import make_settings; "
        "from agent_platform.api.app import create_app; "
        "print(json.dumps(create_app(make_settings()).openapi(), indent=2, sort_keys=True))"
    )
    return sh("uv", "run", "python", "-c", code, quiet=True) + "\n"


def openapi() -> None:
    """Writes the API contract as the code has it now."""
    (ROOT / OPENAPI).write_text(openapi_now(), encoding="utf-8", newline="\n")
    print(f"wrote {OPENAPI}")


def fetch(path: str) -> int:
    # Python does not resolve *.localhost on Windows: call the gateway on loopback with the host name
    request = urllib.request.Request(
        f"http://127.0.0.1{path}", headers={"Host": HOST.removeprefix("http://")}
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return int(response.status)
    except urllib.error.HTTPError as error:
        return error.code


@contextmanager
def member_tenant(token: str) -> Iterator[None]:
    # A member for the token's person, in a tenant that exists only for this check and is removed after it.
    # The values reach SQL as psql variables, never as text of the statement
    subject = json.loads(base64.urlsafe_b64decode(token.split(".")[1] + "=="))["sub"]
    issuer = "http://auth.platform.localhost/realms/platform-dev"
    psql = [*PSQL, "-v", f"tenant={SMOKE_TENANT}", "-v", f"issuer={issuer}", "-v", f"subject={subject}"]
    clean = """
DELETE FROM agent.pending_work WHERE tenant_id = :'tenant';
DELETE FROM agent.budget_balance WHERE tenant_id = :'tenant';
DELETE FROM agent.budget WHERE tenant_id = :'tenant';
DELETE FROM agent.conversation WHERE tenant_id = :'tenant';
DELETE FROM platform.tenant_membership WHERE tenant_id = :'tenant';
DELETE FROM platform.tenant WHERE id = :'tenant';
"""
    seed = """
INSERT INTO platform.tenant (id, tenant_key, name, status)
VALUES (:'tenant', 'agent-smoke', 'Smoke', 'ACTIVE');
WITH known AS (
  SELECT user_id FROM platform.external_identity WHERE issuer = :'issuer' AND subject = :'subject'
), made AS (
  INSERT INTO platform.platform_user (id) SELECT gen_random_uuid() WHERE NOT EXISTS (SELECT 1 FROM known)
  RETURNING id
), linked AS (
  INSERT INTO platform.external_identity (user_id, issuer, subject)
  SELECT id, :'issuer', :'subject' FROM made RETURNING user_id
)
INSERT INTO platform.tenant_membership (tenant_id, user_id, role_code, status)
SELECT :'tenant', user_id, 'TENANT_MEMBER', 'ACTIVE'
FROM (SELECT user_id FROM known UNION ALL SELECT user_id FROM linked) who;
"""
    sh(*psql, "-v", "ON_ERROR_STOP=1", stdin=clean + seed)
    try:
        yield
    finally:
        sh(*psql, stdin=clean, check=False, quiet=True)


def smoke() -> None:
    """The running container, through the gateway, and a real Keycloak token from inside the network."""
    token = sh(
        "node", str(PLATFORM / "INFRA/platform-infra/tests/chat-setup.mjs"), "token", "admin", quiet=True
    )
    inside = (
        """
import json, sys, time, urllib.request as u, urllib.error as e
def call(path, headers, body=None):
    data = None if body is None else json.dumps(body).encode()
    headers = {'Content-Type': 'application/json', **headers}
    request = u.Request('http://127.0.0.1:8000/api/v1' + path, data, headers)
    try:
        with u.urlopen(request, timeout=5) as response:
            return response.status, json.loads(response.read())
    except e.HTTPError as error:
        return error.code, {}
t = sys.stdin.read().strip()
mine = {'Authorization': 'Bearer ' + t}
forged = {'Authorization': 'Bearer ' + t[:-4] + 'AAAA'}
print(call('/me', mine)[0], call('/me', {})[0], call('/me', forged)[0])
member = {**mine, 'X-Tenant-ID': '"""
        + SMOKE_TENANT
        + """'}
_, conversation = call('/conversations', member, {'title': 'smoke'})
path = '/conversations/' + conversation.get('id', 'none') + '/messages'
sent, _ = call(path, member, {'text': 'what time is it?'})
answer = ''
for _ in range(150):
    listed = call(path, member)[1]
    if len(listed) == 2:
        answer = listed[1]['content']
        break
    time.sleep(0.2)
print(sent, bool(answer.strip()))
"""
    )
    with member_tenant(token):
        answers = sh(
            "docker", "compose", "exec", "-T", "agent-api", "python", "-c", inside, stdin=token, quiet=True
        )
    results = {
        "gateway /healthz is 200": fetch("/healthz") == 200,
        "gateway /readyz is 200 (database reachable as agent_app)": fetch("/readyz") == 200,
        "gateway / serves the console": fetch("/") == 200,
        "gateway does not route /api (404 from Traefik)": fetch("/api/v1/me") == 404,
        "Keycloak token accepted; none and a tampered one refused": answers.startswith("200 401 401"),
        "a member's message is queued and answered": answers.endswith("202 True"),
    }
    for name, ok in results.items():
        print(f"{'ok  ' if ok else 'FAIL'}  {name}")
    sys.exit(0 if all(results.values()) else 1)


def failover() -> None:
    """Two instances of the service. The one executing a run is killed with SIGKILL, mid-answer; the other
    must finish the run, once. Takes about a minute: the dead instance's lease has to run out."""
    second = "platform-aiagent-2"
    token = sh(
        "node", str(PLATFORM / "INFRA/platform-infra/tests/chat-setup.mjs"), "token", "admin", quiet=True
    )
    ask = (
        """
import json, sys, urllib.request as u
def call(path, body):
    headers = {'Content-Type': 'application/json', 'Authorization': 'Bearer ' + t, 'X-Tenant-ID': '"""
        + SMOKE_TENANT
        + """'}
    with u.urlopen(u.Request('http://127.0.0.1:8000/api/v1' + path, json.dumps(body).encode(), headers)) as r:
        return json.loads(r.read())
t = sys.stdin.read().strip()
conversation = call('/conversations', {'title': 'failover'})['id']
text = 'answer slowly: ' + 'word ' * 30
print(call('/conversations/' + conversation + '/messages', {'text': text})['run_id'])
"""
    )

    def ask_db(query: str, run_id: str) -> str:
        return sh(*PSQL, "-v", f"run={run_id}", stdin=query, check=False, quiet=True)

    def wait(what: str, done: Callable[[], bool], seconds: int) -> None:
        end = time.monotonic() + seconds
        while not done():
            if time.monotonic() > end:
                sys.exit(f"FAIL  {what} (waited {seconds} s)")
            time.sleep(0.5)

    # On the mock model, whatever .env says: only it can be told to answer slowly enough to be caught
    # (a second env file, because Windows has no empty environment variable to override .env with)
    mock = Path(tempfile.gettempdir()) / "platform-aiagent-mock.env"
    mock.write_text("MODEL_GATEWAY_URL=\n")
    on_mock = ("docker", "compose", "--env-file", ".env", "--env-file", str(mock))
    sh("docker", "rm", "-f", second, check=False, quiet=True)
    sh(*on_mock, "up", "-d", "--wait", quiet=True)
    sh(*on_mock, "run", "-d", "--name", second, "agent-api", quiet=True)
    health = "{{.State.Health.Status}}"
    try:
        wait(
            "the second instance is healthy",
            lambda: sh("docker", "inspect", "-f", health, second, check=False, quiet=True) == "healthy",
            60,
        )
        with member_tenant(token):
            run_id = str(
                UUID(
                    sh(
                        "docker",
                        "compose",
                        "exec",
                        "-T",
                        "agent-api",
                        "python",
                        "-c",
                        ask,
                        stdin=token,
                        quiet=True,
                    )
                )
            )
            streaming = (
                "SELECT r.owner_instance FROM agent.run r WHERE r.id = :'run' AND EXISTS "
                "(SELECT 1 FROM agent.run_event e WHERE e.run_id = r.id AND e.type = 'message.delta');"
            )
            wait("the run is streaming its answer", lambda: ask_db(streaming, run_id) != "", 20)
            owner = ask_db(streaming, run_id)
            names = {
                sh("docker", "inspect", "-f", "{{.Config.Hostname}}", name, quiet=True): name
                for name in ("platform-aiagent", second)
            }
            victim = names[owner.rsplit("-", 1)[0]]
            sh("docker", "kill", "-s", "KILL", victim, quiet=True)
            killed = time.monotonic()
            ended = "SELECT status FROM agent.run WHERE id = :'run' AND finished_at IS NOT NULL;"
            wait("the run ends after its executor was killed", lambda: ask_db(ended, run_id) != "", 120)
            took = time.monotonic() - killed
            facts = ask_db(
                "SELECT r.status, r.counters->>'recoveries', "
                "(SELECT count(*) FROM agent.message m WHERE m.run_id = r.id AND m.role = 'ASSISTANT'), "
                "(SELECT count(*) FILTER (WHERE type = 'run.started') || '|' || "
                "count(*) FILTER (WHERE type = 'message.retracted') || '|' || "
                "count(*) FILTER (WHERE type = 'message.completed') "
                "FROM agent.run_event e WHERE e.run_id = r.id), "
                "(SELECT count(*) FROM agent.reservation v "
                "WHERE v.run_id = r.id AND v.status = 'ORPHANED'), "
                "(SELECT round(extract(epoch FROM max(created_at) - min(created_at))) FROM agent.run_event e "
                "WHERE e.run_id = r.id AND e.type = 'run.started') "
                "FROM agent.run r WHERE r.id = :'run';",
                run_id,
            ).split("|")
    finally:
        sh("docker", "rm", "-f", second, check=False, quiet=True)
        sh("docker", "compose", "up", "-d", "--wait", quiet=True)
    results = {
        f"killed {victim} (SIGKILL) while it streamed; taken over {facts[7]} s after its start, "
        f"ended {took:.0f} s after the kill": True,
        "the run is COMPLETED": facts[0] == "COMPLETED",
        "one recovery was counted": facts[1] == "1",
        "exactly one answer was stored": facts[2] == "1",
        "the run started twice, on two instances": facts[3] == "2",
        "the half-streamed answer was withdrawn once": facts[4] == "1",
        "the answer was completed once": facts[5] == "1",
        "the dead instance's model call was charged as orphaned": facts[6] == "1",
    }
    for name, ok in results.items():
        print(f"{'ok  ' if ok else 'FAIL'}  {name}")
    sys.exit(0 if all(results.values()) else 1)


MODEL_CHECK = """
import asyncio, sys
from decimal import Decimal
from agent_platform.cost import load_prices, normalise
from agent_platform.models.catalogue import chains
from agent_platform.settings import Settings

QUESTION = 'A farmer has 17 sheep, sells 5, then buys twice what is left. How many now? Only the number.'

async def main():
    settings = Settings()
    prices, failed = load_prices(settings.prices), False
    for chain in chains(settings, {'balanced'}).values():
        for name, model in chain:
            plain = model.model_copy(update={'include_response_headers': True})
            whole = await plain.ainvoke(QUESTION, max_tokens=512)
            said = Decimal(whole.response_metadata['headers']['x-litellm-response-cost'])
            used = whole.usage_metadata
            ours = prices.cost(name, normalise(used))
            streamed = None
            async for chunk in model.astream(QUESTION, max_tokens=512):
                streamed = chunk if streamed is None else streamed + chunk
            s = streamed.usage_metadata or {}
            checks = {
                'priced the same as the gateway prices it': abs(ours - said) < Decimal('0.00000001'),
                'input + output = total (nothing billed is left out)':
                    used['input_tokens'] + used['output_tokens'] == used['total_tokens'],
                'a streamed answer reports usage too': bool(s) and s['input_tokens'] == used['input_tokens']
                    and s['input_tokens'] + s['output_tokens'] == s['total_tokens'],
            }
            thinking = (used.get('output_token_details') or {}).get('reasoning', 0)
            print(f"{name}: in {used['input_tokens']} out {used['output_tokens']} (thinking {thinking}) "
                  f"ours ${ours} gateway ${said}")
            for what, ok in checks.items():
                failed |= not ok
                print(('ok    ' if ok else 'FAIL  ') + what)
    sys.exit(1 if failed else 0)

asyncio.run(main())
"""


def model_check() -> None:
    """Live, and it costs a fraction of a cent: every model of the chain is called once plain and once
    streamed through the gateway, and its reported usage, priced with agents/prices.yaml, must equal what
    the gateway itself says the call cost. Run after changing a model, a price or the gateway image."""
    done = subprocess.run(
        ["docker", "compose", "exec", "-T", "agent-api", "python", "-c", MODEL_CHECK], cwd=ROOT
    )
    leaked = sh("docker", "exec", "platform-aiagent", "env", quiet=True)
    safe = "GEMINI" not in leaked and "ANTHROPIC" not in leaked and "OPENAI_API" not in leaked
    print(("ok    " if safe else "FAIL  ") + "the agent container holds no provider key")
    sys.exit(done.returncode or (0 if safe else 1))


TRACE_CHECK = """
import base64, json, os, sys, time, urllib.request as u, urllib.error
from langfuse import Langfuse
t = sys.stdin.read().strip()
H = {'Content-Type': 'application/json', 'Authorization': 'Bearer ' + t, 'X-Tenant-ID': '%s'}
def call(path, body=None):
    data = None if body is None else json.dumps(body).encode()
    with u.urlopen(u.Request('http://127.0.0.1:8000/api/v1' + path, data, H), timeout=10) as r:
        return json.loads(r.read())
c = call('/conversations', {'title': 'trace'})['id']
run = call('/conversations/' + c + '/messages', {'text': 'What time is it right now?'})['run_id']
for _ in range(150):
    time.sleep(0.4)
    if len(call('/conversations/' + c + '/messages')) == 2: break
keys = os.environ['LANGFUSE_PUBLIC_KEY'] + ':' + os.environ['LANGFUSE_SECRET_KEY']
basic = base64.b64encode(keys.encode())
url = (os.environ['LANGFUSE_HOST'] + '/api/public/v2/observations?fields=core,basic,usage,model,io&traceId='
       + Langfuse.create_trace_id(seed=run))
seen = []
for _ in range(60):
    time.sleep(2)
    try:
        with u.urlopen(u.Request(url, headers={'Authorization': 'Basic ' + basic.decode()}), timeout=10) as r:
            seen = json.loads(r.read())['data']
    except urllib.error.HTTPError:
        continue
    # the agent observation ends last: with it, the whole segment has arrived
    if any(o['type'] == 'AGENT' and o.get('endTime') for o in seen): break
g = [o for o in seen if o['type'] == 'GENERATION']
print(json.dumps({
    'run': run, 'conversation': c, 'observations': len(seen),
    'sessions': sorted({o.get('sessionId') for o in seen}), 'users': sorted({o.get('userId') for o in seen}),
    'cost': str(sum(o.get('totalCost') or 0 for o in g)), 'generations': len(g),
    'input': sum((o.get('usageDetails') or {}).get('input', 0) for o in g),
    'output': sum((o.get('usageDetails') or {}).get('output', 0) for o in g),
    'models': sorted({o.get('model') for o in g}),
    'tools': sum(o['type'] == 'TOOL' for o in seen),
    'text': any(o.get('input') or o.get('output') for o in seen),
}))
"""


def trace_check() -> None:
    """Live: one real question with a tool call, then its trace is read back from Langfuse and compared
    with the ledger rows of the same run."""
    token = sh(
        "node", str(PLATFORM / "INFRA/platform-infra/tests/chat-setup.mjs"), "token", "admin", quiet=True
    )
    with member_tenant(token):
        out = sh(
            "docker",
            "compose",
            "exec",
            "-T",
            "agent-api",
            "python",
            "-c",
            TRACE_CHECK % SMOKE_TENANT,
            stdin=token,
            quiet=True,
        )
        seen = json.loads(out.splitlines()[-1])
        run_id = str(UUID(seen["run"]))
        ledger = sh(
            *PSQL,
            "-v",
            f"run={run_id}",
            quiet=True,
            stdin="SELECT count(*), sum(cost), sum(input_tokens), sum(output_tokens), "
            "string_agg(DISTINCT model, ',' ORDER BY model), max(r.user_id::text) "
            "FROM agent.model_invocation i JOIN agent.run r ON r.id = i.run_id WHERE i.run_id = :'run';",
        ).split("|")
    content = env_file(ROOT / ".env").get("TRACE_CONTENT", "false").lower() == "true"
    results = {
        f"the trace of run {run_id[:8]} was stored by Langfuse": seen["observations"] > 0,
        f"model calls: trace {seen['generations']}, ledger {ledger[0]}": seen["generations"]
        == int(ledger[0]),
        f"cost: trace ${seen['cost']}, ledger ${ledger[1]}": abs(
            Decimal(str(seen["cost"] or 0)) - Decimal(ledger[1])
        )
        < Decimal("0.00000001"),
        f"tokens in/out: trace {seen['input']}/{seen['output']}, ledger {ledger[2]}/{ledger[3]}": [
            seen["input"],
            seen["output"],
        ]
        == [int(ledger[2]), int(ledger[3])],
        "the same models": ",".join(seen["models"]) == ledger[4],
        "the trace names the conversation as its session and the person as its user": seen["sessions"]
        == [seen["conversation"]]
        and seen["users"] == [ledger[5]],
        "the tool call is in the trace": seen["tools"] >= 1,
        f"message text in the trace only when TRACE_CONTENT is on (it is {'on' if content else 'off'})": seen[
            "text"
        ]
        == content,
    }
    for name, ok in results.items():
        print(f"{'ok  ' if ok else 'FAIL'}  {name}")
    sys.exit(0 if all(results.values()) else 1)


if __name__ == "__main__":
    commands = {
        f.__name__.replace("_", "-"): f
        for f in (
            doctor,
            db_role,
            up,
            down,
            logs,
            test,
            check,
            smoke,
            failover,
            model_check,
            trace_check,
            openapi,
        )
    }
    if len(sys.argv) < 2 or sys.argv[1] not in commands:
        sys.exit("usage: uv run tasks.py <" + " | ".join(commands) + ">")
    os.chdir(ROOT)
    # Windows: tools that draw with Unicode fail on a redirected cp1252 stream without this
    os.environ.setdefault("PYTHONUTF8", "1")
    commands[sys.argv[1]]()
