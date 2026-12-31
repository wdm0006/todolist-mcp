import socket

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

import kanban_web
from todo_mcp import Todo


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(kanban_web, "engine", None)
    monkeypatch.setattr(kanban_web, "allowed_hostnames", {"localhost"})
    kanban_web.setup_database(str(tmp_path))
    with Session(kanban_web.engine) as session:
        session.add(Todo(description="private task"))
        session.commit()
    return TestClient(kanban_web.app, base_url="http://localhost:8000", follow_redirects=False)


def descriptions():
    with Session(kanban_web.engine) as session:
        return [todo.description for todo in session.exec(select(Todo)).all()]


@pytest.mark.parametrize("origin", ["https://evil.example", "http://localhost:9999", "null", ""])
def test_cross_origin_form_post_is_refused(client, origin):
    response = client.post("/todos", data={"description": "injected"}, headers={"Origin": origin})

    assert response.status_code == 403
    assert descriptions() == ["private task"]


@pytest.mark.parametrize("headers", [{}, {"Origin": "http://localhost:8000"}])
def test_same_origin_and_non_browser_posts_work(client, headers):
    assert client.post("/todos", data={"description": "mine"}, headers=headers).status_code == 303
    assert descriptions() == ["private task", "mine"]


@pytest.mark.parametrize("host", ["evil.example", "evil.example:8000", "localhost.evil.example", "[", ""])
def test_rebound_hostname_cannot_read_or_write(client, host):
    headers = {"Host": host, "Origin": f"http://{host}"}

    for response in (
        client.get("/", headers=headers),
        client.get("/todos/1/details", headers=headers),
        client.delete("/todos/1", headers=headers),
    ):
        assert response.status_code == 400
        assert "private task" not in response.text
    assert descriptions() == ["private task"]


@pytest.mark.parametrize("host", ["localhost", "LOCALHOST:8000", "127.0.0.1:8000", "[::1]:8000", "192.168.1.20:3000"])
def test_local_names_and_ip_addresses_are_served(client, host):
    assert client.get("/", headers={"Host": host}).status_code == 200


def test_bound_and_extra_hostnames_are_served(client):
    kanban_web.allow_hostnames("0.0.0.0", ["Board.example.lan"])  # noqa: S104

    for host in ("board.example.lan", socket.gethostname()):
        assert client.get("/", headers={"Host": host}).status_code == 200
    assert client.get("/", headers={"Host": "evil.example"}).status_code == 400


def test_loopback_bind_adds_no_machine_name(client):
    kanban_web.allow_hostnames("127.0.0.1", [])

    assert kanban_web.allowed_hostnames == {"localhost", "127.0.0.1"}


def test_main_registers_hostnames(client, tmp_path, monkeypatch):
    monkeypatch.setattr("sys.argv", ["kanban_web.py", "--project-dir", str(tmp_path), "--allowed-host", "board.lan"])
    monkeypatch.setattr(kanban_web.uvicorn, "run", lambda *args, **kwargs: None)

    kanban_web.main()

    assert client.get("/", headers={"Host": "board.lan"}).status_code == 200
