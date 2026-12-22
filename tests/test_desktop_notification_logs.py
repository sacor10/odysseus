from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from core.database import NotificationLog
from routes.task import task_routes


@pytest.mark.asyncio
async def test_notification_logs_work_without_login_and_remain_owner_scoped(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{(tmp_path / 'notifications.db').as_posix()}")
    NotificationLog.__table__.create(engine)
    monkeypatch.setattr(task_routes, "SessionLocal", sessionmaker(bind=engine))
    owner = [None]
    monkeypatch.setattr(task_routes, "get_current_user", lambda request: owner[0])
    router = task_routes.setup_task_routes(MagicMock())
    create = next(route.endpoint for route in router.routes if route.path == "/api/tasks/notification-logs" and "POST" in route.methods)
    read = next(route.endpoint for route in router.routes if route.path == "/api/tasks/notification-logs" and "GET" in route.methods)

    class Request:
        async def json(self):
            return {"body": "Ready"}

    request = Request()
    monkeypatch.setenv("AUTH_ENABLED", "false")
    assert await create(request) == {"success": True}
    assert [row["body"] for row in (await read(request))["notifications"]] == ["Ready"]

    monkeypatch.setenv("AUTH_ENABLED", "true")
    assert await read(request) == {"notifications": []}
    with pytest.raises(HTTPException) as exc:
        await create(request)
    assert exc.value.status_code == 401
    owner[0] = "alice"
    assert await read(request) == {"notifications": []}
    assert await create(request) == {"success": True}
    assert len((await read(request))["notifications"]) == 1
    owner[0] = "bob"
    assert await read(request) == {"notifications": []}
    engine.dispose()
