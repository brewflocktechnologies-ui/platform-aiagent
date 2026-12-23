"""The agents dashboard (`aidashboard/`): how it is served, that it cannot turn text into markup, and that
every route it calls is one the API has. What it works out by itself is tested with node."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

HOME = Path("aidashboard")
SCRIPTS = {path.name: path.read_text(encoding="utf-8") for path in (HOME / "js").glob("*.js")}


def test_the_dashboard_is_served_beside_the_console(client: TestClient) -> None:
    page = client.get("/dashboard/")
    assert page.status_code == 200
    assert "default-src 'self'" in page.headers["content-security-policy"]
    assert page.headers["cache-control"] == "no-cache"
    for file in re.findall(r'(?:src|href)="([^"#]+)"', page.text):
        assert client.get(f"/dashboard/{file}").status_code == 200, file
    assert client.get("/dashboard").text == page.text  # sent on to the address with the slash
    assert "Agent console" in client.get("/").text


def test_no_text_becomes_markup_and_nothing_is_inline() -> None:
    page = (HOME / "index.html").read_text(encoding="utf-8")
    assert not re.search(r"<script(?![^>]*\bsrc=)|<style|\son\w+=|\sstyle=", page)
    for name, script in SCRIPTS.items():
        assert not re.search(
            r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|\beval\(|new Function", script
        ), name
        assert not re.search(r"https?://", script), f"{name} names another origin"


def called() -> set[tuple[str, str]]:
    """(method, path) of every call through a workspace's client, `{}` for each value put in."""
    found = set()
    for script in SCRIPTS.values():
        script = script.replace("${base}", "/admin/agents/${slug}")
        script = re.sub(r"\bapi\.(patch|get)\(base\b", r"api.\1(`/admin/agents/${slug}`", script)
        for method, path in re.findall(r"\bapi\.(get|post|put|patch|del)\(\s*[`'](/[^`'?]+)", script):
            found.add((method.replace("del", "delete"), re.sub(r"\$\{[^}]*\}", "{}", path)))
    return found


def test_every_route_it_calls_is_in_the_contract() -> None:
    contract = json.loads(Path("docs/api/openapi.json").read_text(encoding="utf-8"))["paths"]
    known = {
        (method, re.sub(r"\{[^}]*\}", "{}", path.removeprefix("/api/v1")))
        for path, methods in contract.items()
        for method in methods
    }
    # A version is made live, and named, through the one route for aliases
    calls = {(m, re.sub(r"/aliases/production$", "/aliases/{}", p)) for m, p in called()}
    assert len(calls) > 25, "the calls are no longer found: has the way they are written changed?"
    assert calls <= known, calls - known


NODE = shutil.which("node")


@pytest.mark.skipif(NODE is None, reason="node is not installed")
@pytest.mark.parametrize(
    "command",
    [
        ["--test", "tests/dashboard/logic.test.mjs"],
        ["--experimental-vm-modules", "tests/dashboard/parse.mjs"],
    ],
    ids=["what it works out by itself", "every script parses and links"],
)
def test_its_scripts(command: list[str]) -> None:
    done = subprocess.run([str(NODE), *command], capture_output=True, text=True, encoding="utf-8")  # noqa: S603
    assert done.returncode == 0, (done.stdout + done.stderr)[-3000:]
