"""Starting ptili and stopping it: Exit, the port, the browser, the database, content types."""

import json
import os
import socket
import threading
import time
import urllib.request
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from sqlalchemy import func, select

from ptili import cli, db, server
from ptili.config import get_settings
from ptili.models import Course


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def no_run(monkeypatch) -> list:
    """Nothing on the port, and the server only records where it would run."""
    runs = []
    monkeypatch.setattr(server, "port_owner", lambda host, port: None)
    monkeypatch.setattr(server, "run", lambda host, port: runs.append((host, port)))
    return runs


@pytest.fixture
def running() -> Iterator[Callable[[str | None], int]]:
    """Start a web server whose API has this title (or a page if None): its port."""
    servers = []

    def start(title: str | None) -> int:
        body = (
            b"<p>Not an API" if title is None else json.dumps({"info": {"title": title}}).encode()
        )

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args) -> None:
                pass

        httpd = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        servers.append(httpd)
        return httpd.server_address[1]

    yield start
    for httpd in servers:
        httpd.shutdown()
        httpd.server_close()


def test_exit_stops_a_real_server_without_a_signal(db_url, monkeypatch):
    """The whole way, as on Windows: the goodbye page arrives complete, then it stops."""
    monkeypatch.setattr(
        "ptili.routes.pages.shutdown_server", lambda: pytest.fail("signalled the process")
    )
    port = free_port()
    pages = []

    def press_exit() -> None:
        deadline = time.monotonic() + 10
        while not server.answers("127.0.0.1", port) and time.monotonic() < deadline:
            time.sleep(0.05)
        request = urllib.request.Request(f"http://127.0.0.1:{port}/exit", method="POST")
        with urllib.request.urlopen(request, timeout=10) as response:
            pages.append(response.read().decode())

    presser = threading.Thread(target=press_exit, daemon=True)
    presser.start()
    server.run("127.0.0.1", port)  # returns once Exit has stopped it
    presser.join(timeout=10)
    assert "ptili has stopped" in pages[0] and pages[0].rstrip().endswith("</html>")


@pytest.mark.parametrize(("fail", "code"), [(KeyboardInterrupt(), None), (None, 3)])
def test_ctrl_c_and_a_failed_start(db_url, monkeypatch, fail, code):
    class FakeServer:
        started = False  # e.g. the port was taken meanwhile

        def __init__(self, config) -> None:
            pass

        def run(self) -> None:
            if fail:
                raise fail

    monkeypatch.setattr(server.uvicorn, "Server", FakeServer)
    if code is None:
        server.run("127.0.0.1", 8123)  # returns: uvicorn closed everything
        return
    with pytest.raises(SystemExit) as error:
        server.run("127.0.0.1", 8123)
    assert error.value.code == code


def test_who_has_the_port(running, client):
    assert client.get("/openapi.json").json()["info"]["title"] == "ptili"  # the one looked for
    assert server.port_owner("127.0.0.1", free_port()) is None
    assert server.port_owner("127.0.0.1", running("ptili")) == "ptili"
    assert server.port_owner("0.0.0.0", running("ptili")) == "ptili"  # this computer
    assert server.port_owner("127.0.0.1", running("another app")) == "other"
    assert server.port_owner("127.0.0.1", running(None)) == "other"


def test_a_program_that_is_not_a_web_server_has_the_port():
    with socket.create_server(("127.0.0.1", 0)) as listener:

        def greet() -> None:
            for _ in range(2):  # the first connection only checks that somebody answers
                connection, _address = listener.accept()
                with connection:
                    connection.sendall(b"220 mail.example ready\r\n")

        greeter = threading.Thread(target=greet, daemon=True)
        greeter.start()
        assert server.port_owner("127.0.0.1", listener.getsockname()[1]) == "other"
        greeter.join(timeout=5)


@pytest.mark.parametrize("flags", [[], ["--open"]])
def test_already_running(no_run, monkeypatch, capsys, flags):
    opened = []
    monkeypatch.setattr(server, "port_owner", lambda host, port: "ptili")
    monkeypatch.setattr(server.webbrowser, "open", opened.append)
    monkeypatch.setattr(cli, "prepare", lambda content: pytest.fail("touched the database"))
    assert cli.main(["serve", "--port", "8009", *flags]) == 0
    assert "already running at http://127.0.0.1:8009" in capsys.readouterr().out
    assert opened == (["http://127.0.0.1:8009"] if flags else [])
    assert no_run == []


def test_another_program_on_the_port(no_run, monkeypatch, capsys):
    monkeypatch.setattr(server, "port_owner", lambda host, port: "other")
    monkeypatch.setattr(cli, "prepare", lambda content: pytest.fail("touched the database"))
    assert cli.main(["serve"]) == 1
    assert "--port 8007" in capsys.readouterr().err
    assert no_run == []


def test_open_waits_for_the_server(no_run, monkeypatch):
    opened = []
    monkeypatch.setattr(cli, "prepare", lambda content: 0)
    monkeypatch.setattr(server, "open_when_up", lambda url, is_up: opened.append(url))
    assert cli.main(["serve"]) == 0
    assert (opened, no_run) == ([], [("127.0.0.1", 8006)])
    assert cli.main(["serve", "--open", "--port", "8009"]) == 0
    assert (opened, no_run[1:]) == (["http://127.0.0.1:8009"], [("127.0.0.1", 8009)])


@pytest.mark.parametrize(("host", "noted"), [("0.0.0.0", True), ("192.168.1.20", False)])
def test_other_addresses(no_run, monkeypatch, capsys, host, noted):
    monkeypatch.setattr(cli, "prepare", lambda content: 0)
    assert cli.main(["serve", "--host", host]) == 0
    assert ("PTILI_ALLOWED_HOSTS" in capsys.readouterr().out) == noted
    assert no_run == [(host, 8006)]


def test_a_database_that_cannot_be_prepared_stops_the_start(no_run, monkeypatch):
    monkeypatch.setattr(cli, "prepare", lambda content: 1)
    assert cli.main(["serve"]) == 1
    assert no_run == []


def test_first_start_loads_the_courses(no_run, tmp_path, monkeypatch, capsys):
    url = f"sqlite:///{tmp_path / 'new' / 'ptili.db'}"
    monkeypatch.setenv("PTILI_DATABASE_URL", url)
    get_settings.cache_clear()
    db.configure(url)
    try:
        assert cli.main(["serve"]) == 0
        assert "Loading the courses" in capsys.readouterr().out
        with db.session_factory()() as session:
            assert session.scalar(select(func.count()).select_from(Course)) == 10
        assert cli.main(["serve"]) == 0
        assert "Loading the courses" not in capsys.readouterr().out  # only the first time
        assert len(no_run) == 2
    finally:
        db.get_engine().dispose()
        get_settings.cache_clear()


def test_opens_the_browser_once_up(monkeypatch):
    opened, up = [], iter([False, False, True])
    monkeypatch.setattr(server.webbrowser, "open", opened.append)
    server.open_when_up("http://127.0.0.1:8006", lambda: next(up)).join(timeout=5)
    assert opened == ["http://127.0.0.1:8006"]
    server.open_when_up("http://127.0.0.1:8006", lambda: False, timeout=0.3).join(timeout=5)
    assert len(opened) == 1  # gave up


@pytest.mark.parametrize(
    ("host", "url"),
    [
        ("127.0.0.1", "http://127.0.0.1:80"),
        ("0.0.0.0", "http://127.0.0.1:80"),
        ("::", "http://[::1]:80"),
        ("[::1]", "http://[::1]:80"),
        ("localhost", "http://localhost:80"),
    ],
)
def test_browser_url(host, url):
    assert server.browser_url(host, 80) == url


@pytest.mark.parametrize(
    ("name", "content_type"),
    [
        ("css/app.css", "text/css"),
        ("js/charts.js", "text/javascript"),
        ("favicon.svg", "image/svg+xml"),
    ],
)
def test_static_files_have_their_content_type(client, name, content_type):
    assert client.get(f"/static/{name}").headers["content-type"].startswith(content_type)


def test_reload_restarts_a_worker_with_the_same_host(no_run, monkeypatch):
    """``make serve``: the worker process reads its settings again, so the host goes there."""
    ran = []
    monkeypatch.setattr(server.uvicorn, "run", lambda app, **options: ran.append((app, options)))
    monkeypatch.setenv("PTILI_HOST", "")  # so that it is put back
    monkeypatch.setattr(cli, "prepare", lambda content_dir: 0)
    assert cli.main(["serve", "--reload", "--host", "127.0.0.2", "--port", "8123"]) == 0
    assert no_run == []
    [(app, options)] = ran
    assert app == "ptili.main:app" and options["reload"] is True
    assert (options["host"], options["port"]) == ("127.0.0.2", 8123)
    assert os.environ["PTILI_HOST"] == "127.0.0.2"
