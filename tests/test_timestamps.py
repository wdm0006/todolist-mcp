import os
import shutil
import subprocess
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel, create_engine

import kanban_web
import todo_mcp
from test_kanban_web_escaping import extract_js_function


@pytest.fixture
def test_engine(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'timestamps.db'}")
    SQLModel.metadata.create_all(engine)
    monkeypatch.setattr(todo_mcp, "engine", engine)
    monkeypatch.setattr(kanban_web, "engine", engine)
    yield engine


def utc_bounds():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def assert_naive_utc_timestamp(value, before, after):
    timestamp = datetime.fromisoformat(value) if isinstance(value, str) else value
    assert before <= timestamp <= after
    assert timestamp.tzinfo is None
    if isinstance(value, str):
        assert not value.endswith(("Z", "+00:00"))


def test_mcp_operations_emit_naive_utc_timestamps(test_engine):
    before_create = utc_bounds()
    blocker = todo_mcp.add_item("Blocker")
    blocked = todo_mcp.add_item("Blocked")
    after_create = utc_bounds()

    for item in (blocker, blocked):
        assert_naive_utc_timestamp(item["created_at"], before_create, after_create)
        assert_naive_utc_timestamp(item["updated_at"], before_create, after_create)

    before_dependency = utc_bounds()
    dependency = todo_mcp.add_dependency(blocker["id"], blocked["id"])["dependency"]
    after_dependency = utc_bounds()
    assert_naive_utc_timestamp(dependency["created_at"], before_dependency, after_dependency)

    before_update = utc_bounds()
    updated = todo_mcp.update_item(blocked["id"], status="in_progress")
    after_update = utc_bounds()
    assert_naive_utc_timestamp(updated["updated_at"], before_update, after_update)


def test_web_status_update_uses_naive_utc_timestamp(test_engine):
    with Session(test_engine) as session:
        todo = todo_mcp.Todo(description="Move me")
        session.add(todo)
        session.commit()
        session.refresh(todo)
        todo_id = todo.id

    def override_get_session():
        with Session(test_engine) as session:
            yield session

    kanban_web.app.dependency_overrides[kanban_web.get_session] = override_get_session
    try:
        before = utc_bounds()
        response = TestClient(kanban_web.app, base_url="http://localhost").put(
            f"/todos/{todo_id}/status", data={"status": "done"}
        )
        after = utc_bounds()
    finally:
        kanban_web.app.dependency_overrides.clear()

    assert response.status_code == 200
    with Session(test_engine) as session:
        updated_at = session.get(todo_mcp.Todo, todo_id).updated_at
    assert_naive_utc_timestamp(updated_at, before, after)


@pytest.mark.skipif(shutil.which("node") is None, reason="node is required to execute the modal renderer")
def test_detail_modal_displays_naive_utc_in_local_time():
    script = "\n".join(
        [
            extract_js_function(kanban_web.HTML_BASE, "escapeHtml"),
            extract_js_function(kanban_web.HTML_BASE, "populateDetailModal"),
            "let rendered = '';",
            "globalThis.document = { getElementById: () => ({ set innerHTML(v) { rendered = v; } }) };",
            "const created = '2026-01-01T23:30:00', updated = '2026-06-15T01:15:00';",
            "populateDetailModal({created_at: created, updated_at: updated, status: 'open', priority: 'high'});",
            "for (const value of [created, updated]) {",
            "    require('node:assert').ok(rendered.includes(new Date(value + 'Z').toLocaleString()));",
            "}",
        ]
    )
    subprocess.run(  # noqa: S603
        [shutil.which("node"), "-e", script], env={**os.environ, "TZ": "Asia/Shanghai"}, check=True
    )
