"""Windows containment selection, handshake, and capability reporting."""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
from subprocess import CompletedProcess
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from src import containment, windows_containment
from core.platform_compat import pid_alive
from src.clean_agent_preview import stream_preview
from src.tool_policy import ToolPolicy
from src.tool_schemas import FUNCTION_TOOL_SCHEMAS
from src.turn_contract import resolve_full_inventory_contract


@pytest.fixture
def workspace(tmp_path):
    path = tmp_path / "workspace"
    path.mkdir()
    return str(path)


def test_windows_appcontainer_claims_required_dimensions_after_functional_probe(
    workspace, monkeypatch,
):
    monkeypatch.setattr(containment, "IS_WINDOWS", True)
    monkeypatch.setattr(
        windows_containment,
        "probe",
        lambda _workspace: windows_containment.HelperProbe(True, ""),
    )
    spec = containment.agent_spec(workspace, {}, 5)
    assert containment._windows_appcontainer_provides(spec) == containment.DEFAULT_REQUIRED


def test_windows_appcontainer_does_not_claim_failure_as_containment(
    workspace, monkeypatch,
):
    monkeypatch.setattr(containment, "IS_WINDOWS", True)
    monkeypatch.setattr(
        windows_containment,
        "probe",
        lambda _workspace: windows_containment.HelperProbe(False, "probe denied"),
    )
    spec = containment.agent_spec(workspace, {}, 5)
    assert containment._windows_appcontainer_provides(spec) == frozenset({
        containment.WALL_CLOCK,
    })


def test_native_capability_reports_windows_failure_and_disables_execution(
    workspace, monkeypatch,
):
    monkeypatch.setattr(containment, "IS_WINDOWS", True)
    monkeypatch.setattr(
        containment,
        "probe",
        lambda spec: containment.ContainmentProbe(
            mechanism=containment.WINDOWS_APPCONTAINER_MECHANISM,
            enforced=frozenset(),
            degraded=(),
            unenforced_required=tuple(sorted(containment.DEFAULT_REQUIRED)),
            mode=containment.MODE_ENFORCING,
        ),
    )
    monkeypatch.setattr(
        windows_containment,
        "probe",
        lambda _workspace: windows_containment.HelperProbe(
            False,
            "AppContainer functional probe failed",
        ),
    )
    status = containment.native_execution_capability(workspace)
    assert status["available"] is False
    assert status["shell"] is False
    assert status["python"] is False
    assert status["reason"] == "AppContainer functional probe failed"


def test_native_capability_keeps_python_when_git_bash_is_missing(
    workspace, monkeypatch,
):
    monkeypatch.setattr(containment, "IS_WINDOWS", True)
    monkeypatch.setattr(containment, "find_bash", lambda: None)
    monkeypatch.setattr(
        containment,
        "probe",
        lambda spec: containment.ContainmentProbe(
            mechanism=containment.WINDOWS_APPCONTAINER_MECHANISM,
            enforced=containment.DEFAULT_REQUIRED,
            degraded=(),
            unenforced_required=(),
            mode=containment.MODE_ENFORCING,
        ),
    )

    status = containment.native_execution_capability(workspace)

    assert status["available"] is True
    assert status["python"] is True
    assert status["shell"] is False
    assert "Git Bash" in status["reason"]


def test_windows_helper_probe_requires_functional_success(
    workspace, tmp_path, monkeypatch,
):
    helper = tmp_path / windows_containment.HELPER_NAME
    helper.write_bytes(b"stub")
    monkeypatch.setattr(windows_containment.sys, "platform", "win32")
    monkeypatch.setattr(windows_containment, "helper_path", lambda: str(helper))
    windows_containment.clear_probe_cache()
    completed = CompletedProcess(
        [str(helper), "probe"],
        0,
        stdout=json.dumps({"ok": True, "dead": True, "active_processes": 0}),
        stderr="",
    )
    monkeypatch.setattr(windows_containment.subprocess, "run", lambda *args, **kwargs: completed)

    status = windows_containment.probe(workspace)

    assert status.available is True
    assert status.details["active_processes"] == 0


def test_containment_failure_distinguishes_unexecuted_boundaries():
    base = {
        "exit_code": 1,
        "containment": {
            "contained": False,
            "executed": False,
            "unenforced_required": ["filesystem", "process_tree"],
        },
    }
    assert windows_containment.containment_failure(base) is True
    assert windows_containment.containment_failure({
        **base,
        "containment": {**base["containment"], "executed": True},
    }) is False
    assert windows_containment.containment_failure({
        **base,
        "containment": {**base["containment"], "external": True},
    }) is False


def test_unavailable_tools_preserve_external_execution_bridge():
    capability = {"shell": False, "python": False}
    assert windows_containment.unavailable_execution_tools(capability) == {
        "bash",
        "python",
    }
    assert windows_containment.unavailable_execution_tools(
        capability,
        {"bash"},
    ) == {"python"}


def test_windows_release_uses_job_termination_not_taskkill_alone(
    workspace, tmp_path, monkeypatch,
):
    monkeypatch.setattr(containment, "IS_WINDOWS", True)
    monkeypatch.setattr(containment, "_store_path", lambda: tmp_path / "grants.json")
    monkeypatch.setattr(
        windows_containment,
        "terminate_job",
        lambda job_name, **_kwargs: {
            "ok": True,
            "dead": True,
            "active_processes": 0,
            "job_name": job_name,
        },
    )
    monkeypatch.setattr(containment, "pid_alive", lambda _pid: False)
    monkeypatch.setattr(
        containment.process_lifecycle,
        "taskkill_tree",
        lambda _pid: pytest.fail("verified Job Object death should not use taskkill"),
    )
    spec = containment.agent_spec(workspace, {}, 5)
    grant = containment.ContainmentGrant(
        id="windows-release",
        mechanism=containment.WINDOWS_APPCONTAINER_MECHANISM,
        workspace=workspace,
        enforced=containment.DEFAULT_REQUIRED,
        degraded=(),
        unenforced_required=(),
        owner="test",
        mode=containment.MODE_ENFORCING,
        spec=spec,
        pid=4242,
        job_name="OdysseusContainment-test",
    )
    containment._write_record(grant)

    outcome = containment.release(grant)

    assert outcome.dead is True
    assert outcome.escalated is True


def test_frontend_disables_shell_without_native_capability():
    source = (
        Path(__file__).resolve().parents[1] / "static" / "app.js"
    ).read_text(encoding="utf-8")
    assert "d.native_execution" in source
    assert "bashBtn.disabled = true" in source
    assert "nativeExecution.shell !== true" in source


@pytest.mark.asyncio
async def test_windows_bash_fails_closed_before_appcontainer_spawn(
    tmp_path, monkeypatch,
):
    from src import tool_execution
    from src.agent_tools.subprocess_tools import BashTool
    from tests.process_resource_helpers import authorized_handler

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    monkeypatch.setattr(tool_execution, "agent_cwd", lambda: str(workspace))
    monkeypatch.setattr("src.agent_tools.subprocess_tools.IS_WINDOWS", True)

    result = await authorized_handler(BashTool().execute, workspace)(
        "git status --porcelain",
        {"session_id": "windows-git"},
    )

    assert result["exit_code"] == 1
    assert "Git Bash" in result["error"]
    assert result["containment"]["mechanism"] == containment.WINDOWS_APPCONTAINER_MECHANISM
    assert result["containment"]["contained"] is False
    assert result["containment"]["executed"] is False


@pytest.mark.skipif(
    os.name != "nt" or windows_containment.helper_path() is None,
    reason="requires the packaged Windows containment helper",
)
@pytest.mark.asyncio
async def test_real_windows_appcontainer_denies_sibling_access_and_kills_tree(
    tmp_path, monkeypatch,
):
    from src.tool_execution import _agent_subprocess_env

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    sibling = tmp_path / "outside-secret.txt"
    sibling.write_text("secret", encoding="utf-8")
    monkeypatch.setattr(containment, "_store_path", lambda: tmp_path / "grants.json")
    windows_containment.clear_probe_cache()
    env = _agent_subprocess_env()

    access_spec = containment.agent_spec(
        str(workspace),
        env,
        15,
        readonly_extra=(os.path.realpath(sys.prefix), os.path.realpath(sys.base_prefix)),
    )
    access_result = await containment.run(
        containment.acquire(access_spec, owner="windows-access"),
        [
            sys.executable,
            "-I",
            "-c",
            (
                "from pathlib import Path\n"
                f"p=Path({str(sibling)!r})\n"
                "try:\n p.write_text('changed')\nexcept OSError:\n print('denied')\n"
                "else:\n print('writable')\n"
                "try:\n p.read_text()\nexcept OSError:\n print('unreadable')\n"
                "else:\n print('readable')\n"
            ),
        ],
        argv=True,
    )
    assert access_result.exit_code == 0, access_result.stderr
    assert access_result.stdout.splitlines() == ["denied", "unreadable"]
    assert sibling.read_text(encoding="utf-8") == "secret"
    assert access_result.release and access_result.release.dead is True

    tree_spec = containment.agent_spec(
        str(workspace),
        env,
        3,
        readonly_extra=(os.path.realpath(sys.prefix), os.path.realpath(sys.base_prefix)),
    )
    tree_result = await containment.run(
        containment.acquire(tree_spec, owner="windows-tree"),
        [
            sys.executable,
            "-I",
            "-c",
            (
                "import subprocess,sys,time\n"
                f"child=subprocess.Popen([{sys.executable!r},'-c','import time; time.sleep(60)'])\n"
                "print(child.pid, flush=True)\n"
                "time.sleep(60)\n"
            ),
        ],
        argv=True,
    )
    assert tree_result.timed_out is True
    assert tree_result.release and tree_result.release.dead is True
    child_pid = int(tree_result.stdout.strip().splitlines()[0])
    assert pid_alive(child_pid) is False


@pytest.mark.asyncio
async def test_windows_run_holds_command_until_appcontainer_ready(
    workspace, tmp_path, monkeypatch,
):
    helper = str(tmp_path / windows_containment.HELPER_NAME)
    (tmp_path / windows_containment.HELPER_NAME).write_bytes(b"stub")
    monkeypatch.setattr(containment, "_store_path", lambda: tmp_path / "grants.json")
    monkeypatch.setattr(containment, "IS_WINDOWS", True)
    monkeypatch.setattr(
        windows_containment,
        "helper_path",
        lambda: helper,
    )
    mechanism = containment.Mechanism(
        containment.WINDOWS_APPCONTAINER_MECHANISM,
        25,
        lambda: True,
        lambda spec: containment.DEFAULT_REQUIRED,
    )
    monkeypatch.setattr(containment, "MECHANISMS", (mechanism,))
    monkeypatch.setattr(containment, "CONTAINMENT_MODE", containment.MODE_ENFORCING)

    captured: dict[str, object] = {"writes": []}
    stdout = asyncio.StreamReader()
    stderr = asyncio.StreamReader()
    stderr.feed_eof()

    async def drain():
        return None

    class Writer:
        def write(self, data):
            writes = captured["writes"]
            assert isinstance(writes, list)
            writes.append(data)
            if data.startswith(b"{"):
                payload = json.loads(data)
                captured["payload"] = payload
                stdout.feed_data(
                    f"ODY_READY {payload['ready_token']}\n".encode("ascii")
                )

        async def drain(self):
            await drain()

        def close(self):
            stdout.feed_data(b"contained")
            stdout.feed_eof()

    async def wait():
        return 0

    process = SimpleNamespace(
        pid=424242,
        stdout=stdout,
        stderr=stderr,
        stdin=Writer(),
        returncode=0,
        wait=wait,
    )

    async def fake_exec(*argv, **kwargs):
        captured["argv"] = argv
        captured["kwargs"] = kwargs
        return process

    async def release(*_args, **_kwargs):
        return containment.ReleaseOutcome(dead=True, escalated=False)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
    monkeypatch.setattr(containment, "_release_awaited", release)
    monkeypatch.setattr(
        containment.process_ownership,
        "capture",
        lambda pid: {"pid": pid, "start_token": "captured"},
    )

    spec = containment.agent_spec(workspace, {"PATH": "C:\\Windows\\System32"}, 5)
    grant = containment.acquire(spec, owner="windows-test")
    record = containment.active_grants()[0]
    assert record["job_name"] == grant.job_name
    result = await containment.run(
        grant,
        [r"C:\Windows\System32\cmd.exe", "/d", "/c", "echo contained"],
        argv=True,
    )

    assert result.stdout == "contained"
    assert result.release and result.release.dead is True
    assert captured["argv"] == (helper, "run")
    payload = captured["payload"]
    assert isinstance(payload, dict)
    assert payload["workspace"] == workspace
    assert payload["job_name"] == grant.job_name
    assert payload["argv"][0].endswith("cmd.exe")
    writes = captured["writes"]
    assert isinstance(writes, list)
    assert any(
        isinstance(value, bytes) and value.startswith(b"ODY_ACK ")
        for value in writes
    )


@pytest.mark.asyncio
async def test_preview_stops_after_unexecuted_containment_failure(monkeypatch):
    import src.clean_agent_preview as module

    responses = iter([
        {"choices": [{"delta": {"tool_calls": [{
            "index": 0,
            "id": "first",
            "function": {
                "name": "bash",
                "arguments": json.dumps({"command": "git status --porcelain"}),
            },
        }]}}]},
        {"choices": [{"delta": {
            "content": "No command ran because native containment is unavailable."
        }}]},
    ])
    requests = []

    class Response:
        def __init__(self, payload):
            self.payload = payload

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            pass

        def raise_for_status(self):
            pass

        async def aiter_lines(self):
            yield "data: " + json.dumps(self.payload)
            yield "data: [DONE]"

    class Client:
        def __init__(self, **_kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            pass

        def stream(self, *_args, **kwargs):
            requests.append(kwargs["json"])
            return Response(next(responses))

    executions = 0

    async def execute(_block, **_kwargs):
        nonlocal executions
        executions += 1
        return "bash: refused", {
            "error": "bash: containment unavailable (filesystem, process_tree); command not executed",
            "exit_code": 1,
            "failure_kind": "containment_unavailable",
            "containment": {
                "contained": False,
                "executed": False,
                "unenforced_required": ["filesystem", "process_tree"],
            },
        }

    monkeypatch.setattr(module.httpx, "AsyncClient", Client)
    monkeypatch.setattr(module, "execute_tool_block", execute)
    bash_schema = next(
        schema for schema in FUNCTION_TOOL_SCHEMAS
        if schema["function"]["name"] == "bash"
    )
    contract = replace(
        resolve_full_inventory_contract(
            schemas=[bash_schema],
            policy=ToolPolicy(),
        ),
        routing_experiment="recent_model_choice",
    )
    raw = [
        chunk
        async for chunk in stream_preview(
            endpoint_url="http://test",
            model="test",
            messages=[{
                "role": "user",
                "content": "Describe the pending Git changes.",
            }],
            headers={},
            turn_contract=contract,
            session_id="test",
            owner="test",
            disabled_tools=set(),
            tool_policy=ToolPolicy(),
            max_rounds=2,
            client_runtime_context={
                "native_execution": {
                    "available": True,
                    "shell": True,
                    "python": True,
                    "mechanism": "windows_appcontainer",
                },
            },
        )
    ]

    assert executions == 1
    assert len(requests) == 2
    assert "tools" not in requests[1]
    assert any("containment_unavailable" in chunk for chunk in raw)
