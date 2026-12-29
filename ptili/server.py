"""Run the app: ``ptili serve``, which the double-click files of Windows use too."""

import json
import mimetypes
import os
import socket
import sys
import threading
import time
import urllib.request
import webbrowser
from collections.abc import Callable
from http.client import HTTPException

import uvicorn

from ptili.config import PACKAGE_DIR, get_settings

WAIT_FOR_SERVER_S = 60  # how long --open waits for the server before giving up
WILDCARD_BINDS = ("", "0.0.0.0", "::")  # "every address" when bound to: not a host's name


def fix_content_types() -> None:
    """Windows takes these from its registry, where some are missing and other programs may
    have changed the rest. Browsers refuse scripts and styles that come as plain text."""
    for suffix, media_type in {
        ".js": "text/javascript",
        ".css": "text/css",
        ".svg": "image/svg+xml",
    }.items():
        mimetypes.add_type(media_type, suffix)


def local_host(host: str) -> str:
    """The host to reach ptili at from this computer: itself when bound to every address."""
    host = host.strip("[]")
    return {"0.0.0.0": "127.0.0.1", "": "127.0.0.1", "::": "::1"}.get(host, host)


def browser_url(host: str, port: int) -> str:
    """The address to open ptili at in a browser."""
    host = local_host(host)
    return f"http://{f'[{host}]' if ':' in host else host}:{port}"


def answers(host: str, port: int) -> bool:
    """Whether a program answers at this host and port."""
    try:
        with socket.create_connection((local_host(host), port), timeout=1):
            return True
    except OSError:
        return False


def port_owner(host: str, port: int) -> str | None:
    """Who answers at this host and port: None if nobody (the port is free), "ptili" if a
    ptili (its API is titled so), else "other"."""
    if not answers(host, port):
        return None
    try:
        with urllib.request.urlopen(f"{browser_url(host, port)}/openapi.json", timeout=5) as res:
            title = json.load(res).get("info", {}).get("title")
    except (OSError, ValueError, AttributeError, HTTPException):  # not a web server, or not ours
        return "other"
    return "ptili" if title == "ptili" else "other"


def open_when_up(
    url: str, is_up: Callable[[], bool], timeout: float = WAIT_FOR_SERVER_S
) -> threading.Thread:
    """Open ``url`` in the default browser once the server is up, from a thread: the server
    runs meanwhile."""

    def wait_and_open() -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if is_up():
                webbrowser.open(url)
                return
            time.sleep(0.2)

    thread = threading.Thread(target=wait_and_open, name="open-browser", daemon=True)
    thread.start()
    return thread


def run(host: str, port: int) -> None:
    """Serve ptili until Exit or Ctrl+C. Exit asks the server itself to stop: on Windows a
    signal would end the process on the spot, open requests included."""
    from ptili.main import create_app

    app = create_app(host)
    server = uvicorn.Server(uvicorn.Config(app, host=host, port=port))

    def stop() -> None:
        server.should_exit = True

    app.state.stop = stop
    try:
        server.run()
    except KeyboardInterrupt:  # Ctrl+C, after uvicorn has closed everything
        return
    if not server.started:
        sys.exit(3)  # as uvicorn.run does, e.g. when the port is taken


def run_reloading(host: str, port: int) -> None:
    """Serve ptili from a worker process that restarts when the code changes. Exit stops this
    process, which then stops the worker (see ``ptili.routes.pages.shutdown_server``)."""
    os.environ["PTILI_HOST"] = host  # the worker reads its settings again
    uvicorn.run("ptili.main:app", host=host, port=port, reload=True, reload_dirs=[str(PACKAGE_DIR)])


def serve(
    host: str,
    port: int,
    prepare: Callable[[], int],
    open_browser: bool = False,
    reload: bool = False,
) -> int:
    """Start ptili, unless it already runs or its port is taken. ``prepare`` gets the database
    ready first, and stops the start with an exit code other than 0."""
    url = browser_url(host, port)
    owner = port_owner(host, port)
    if owner == "ptili":
        print(f"ptili is already running at {url}")
        if open_browser:
            webbrowser.open(url)
        return 0
    if owner == "other":
        print(
            f"ptili did not start: another program is using port {port}.\n"
            f"Start ptili on another one, e.g. with --port {port + 100}.",
            file=sys.stderr,
        )
        return 1
    if code := prepare():
        return code
    if host in WILDCARD_BINDS and not get_settings().allowed_hosts:
        print(
            "Note: other devices can reach this address, but ptili only answers to this\n"
            "computer's own names. To open it from them, list the names or addresses you'll use\n"
            "in PTILI_ALLOWED_HOSTS, separated by commas."
        )
    if open_browser:
        open_when_up(url, lambda: answers(host, port))
    print(f"ptili runs at {url} while this window is open.")
    print("Exit, at the top right of the app, stops it.", flush=True)
    (run_reloading if reload else run)(host, port)
    return 0
