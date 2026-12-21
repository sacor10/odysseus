import httpx
import pytest
from fastapi import FastAPI

import routes.cookbook_routes as cookbook_routes
from core import platform_compat
from core.middleware import INTERNAL_TOOL_HEADER, INTERNAL_TOOL_TOKEN


@pytest.mark.asyncio
async def test_local_gpu_probe_suppresses_windows_console(monkeypatch):
    monkeypatch.setattr(platform_compat, "IS_WINDOWS", True)
    spawned = []

    class Process:
        returncode = 0

        def __init__(self, output):
            self.output = output

        async def communicate(self):
            return self.output, b""

    async def create_process(*args, **kwargs):
        spawned.append(kwargs)
        command = " ".join(args)
        if "--query-compute-apps" in command:
            return Process(b"")
        return Process(b"0, NVIDIA RTX 5090, 12000, 24000, 12000, 10, GPU-test")

    monkeypatch.setattr(cookbook_routes.asyncio, "create_subprocess_exec", create_process)
    app = FastAPI()
    app.include_router(cookbook_routes.setup_cookbook_routes())

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
        headers={INTERNAL_TOOL_HEADER: INTERNAL_TOOL_TOKEN},
    ) as client:
        response = await client.get("/api/cookbook/gpus")

    assert response.status_code == 200
    assert response.json()["gpus"][0]["name"] == "NVIDIA RTX 5090"
    assert len(spawned) == 2
    assert all(
        options["creationflags"] == getattr(
            platform_compat.subprocess, "CREATE_NO_WINDOW", 0x08000000
        )
        for options in spawned
    )
