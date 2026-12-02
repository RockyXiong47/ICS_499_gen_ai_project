"""Planner server (standard library only).

Typical use:
    python server.py adduser alice
    python server.py serve --host 0.0.0.0 --port 8765 --cert cert.pem --key key.pem

Other commands:  passwd NAME | deluser NAME | listusers | import NAME planner.json

API (JSON):
    POST   /api/login          {username, password}  -> {token, username, expires}
    POST   /api/logout         (Authorization: Bearer <token>)
    GET    /api/me
    GET    /api/tasks
    POST   /api/tasks          {title, due?, description?, priority?, done?, id?, index?}
    PATCH  /api/tasks/<id>     any of: title, due, description, priority, done
    DELETE /api/tasks/<id>
"""
from __future__ import annotations

import argparse
import getpass
import json
import math
import socket
import ssl
import sys
import traceback
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Optional
from urllib.parse import unquote, urlsplit

from model import JsonStorage
from server_auth import (
    MAX_PASSWORD_LEN,
    LoginRateLimiter,
    SessionStore,
    UserStore,
    normalize_username,
)
from server_tasks import (
    ID_RE,
    ConflictError,
    NotFoundError,
    TaskRegistry,
    UserTasks,
    ValidationError,
    clean_task_fields,
)

DEFAULT_DATA_DIR = Path(__file__).with_name("server_data")
MAX_BODY = 64 * 1024


class HttpError(Exception):
    def __init__(self, status: int, message: str, headers: Optional[dict] = None):
        super().__init__(message)
        self.status, self.message, self.headers = status, message, headers or {}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "PlannerServer"
    sys_version = ""
    timeout = 20  # seconds; stops a stalled client from holding a thread forever

    # ------------------------------------------------------------------
    def setup(self) -> None:
        if isinstance(self.request, ssl.SSLSocket):
            # The TLS handshake happens here, on this request's own thread,
            # so a slow or hostile client can't block the accept loop.
            self.request.settimeout(self.timeout)
            self.request.do_handshake()
        super().setup()

    def log_message(self, fmt: str, *args) -> None:
        if not getattr(self.server, "quiet", False):
            super().log_message(fmt, *args)

    def do_GET(self) -> None:
        self._dispatch()

    def do_POST(self) -> None:
        self._dispatch()

    def do_PATCH(self) -> None:
        self._dispatch()

    def do_DELETE(self) -> None:
        self._dispatch()

    # ------------------------------------------------------------------
    def _dispatch(self) -> None:
        try:
            body = self._read_body()
            # Split first, then unquote, so an encoded "/" can't create extra path levels.
            parts = [unquote(p) for p in urlsplit(self.path).path.split("/") if p]
            self._route(self.command, parts, body)
        except HttpError as exc:
            self._send_json(exc.status, {"error": exc.message}, exc.headers)
        except ValidationError as exc:
            self._send_json(400, {"error": str(exc)})
        except NotFoundError as exc:
            self._send_json(404, {"error": str(exc)})
        except ConflictError as exc:
            self._send_json(409, {"error": str(exc)})
        except (ConnectionError, TimeoutError, socket.timeout):
            self.close_connection = True
        except Exception:
            traceback.print_exc()
            self.close_connection = True
            try:
                self._send_json(500, {"error": "Internal server error."})
            except OSError:
                pass

    def _read_body(self) -> bytes:
        if self.headers.get("Transfer-Encoding"):
            self.close_connection = True
            raise HttpError(411, "Send a Content-Length instead of chunked encoding.")
        raw = self.headers.get("Content-Length")
        if raw is None:
            return b""
        try:
            length = int(raw)
        except ValueError:
            self.close_connection = True
            raise HttpError(400, "Bad Content-Length.")
        if length < 0 or length > MAX_BODY:
            self.close_connection = True  # don't try to read an oversized body
            raise HttpError(413, "Request too large.")
        return self.rfile.read(length) if length else b""

    def _json(self, body: bytes) -> dict:
        if not body:
            raise ValidationError("A JSON body is required.")
        try:
            data = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ValidationError("Body must be valid JSON.")
        if not isinstance(data, dict):
            raise ValidationError("Body must be a JSON object.")
        return data

    def _send_json(self, status: int, payload: object, headers: Optional[dict] = None) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    @staticmethod
    def _require(method: str, *allowed: str) -> None:
        if method not in allowed:
            raise HttpError(405, "Method not allowed.", {"Allow": ", ".join(allowed)})

    # ------------------------------------------------------------------
    def _route(self, method: str, parts: list[str], body: bytes) -> None:
        if parts == ["api", "health"]:
            self._require(method, "GET")
            self._send_json(200, {"ok": True})
            return
        if parts == ["api", "login"]:
            self._require(method, "POST")
            self._login(self._json(body))
            return
        if not parts or parts[0] != "api":
            raise HttpError(404, "Not found.")

        username, token = self._authenticate()

        if parts == ["api", "me"]:
            self._require(method, "GET")
            self._send_json(200, {"username": username})
        elif parts == ["api", "logout"]:
            self._require(method, "POST")
            self.server.sessions.revoke(token)
            self._send_json(200, {"ok": True})
        elif parts[:2] == ["api", "tasks"] and len(parts) == 2:
            self._require(method, "GET", "POST")
            store = self.server.registry.get(username)
            if method == "GET":
                self._send_json(200, {"tasks": [asdict(t) for t in store.list()]})
            else:
                self._create_task(store, self._json(body))
        elif parts[:2] == ["api", "tasks"] and len(parts) == 3:
            self._require(method, "PATCH", "DELETE")
            store = self.server.registry.get(username)
            if method == "PATCH":
                task = store.update(parts[2], clean_task_fields(self._json(body), partial=True))
                self._send_json(200, {"task": asdict(task)})
            else:
                store.delete(parts[2])
                self._send_json(200, {"ok": True})
        else:
            raise HttpError(404, "Not found.")

    def _authenticate(self) -> tuple[str, str]:
        scheme, _, token = self.headers.get("Authorization", "").partition(" ")
        token = token.strip()
        if scheme.lower() != "bearer" or not token or len(token) > 200:
            raise HttpError(401, "Please log in.", {"WWW-Authenticate": "Bearer"})
        found = self.server.sessions.lookup(token)
        if found is None:
            raise HttpError(401, "Your session has expired. Please log in again.")
        username, uid = found
        if self.server.users.uid(username) != uid:   # user deleted or password changed
            self.server.sessions.revoke(token)
            raise HttpError(401, "Your session has expired. Please log in again.")
        return username, token

    def _login(self, data: dict) -> None:
        username, password = data.get("username"), data.get("password")
        if not isinstance(username, str) or not isinstance(password, str) or not username or not password:
            raise ValidationError("Username and password are required.")
        if len(password) > MAX_PASSWORD_LEN or len(username) > 64:
            raise HttpError(401, "Invalid username or password.")

        limiter = self.server.limiter
        keys = (f"ip:{self.client_address[0]}", f"user:{username.strip().lower()[:32]}")
        wait = max(limiter.blocked_for(k) for k in keys)
        if wait > 0:
            seconds = math.ceil(wait)
            raise HttpError(429, f"Too many failed attempts. Try again in {seconds} seconds.",
                            {"Retry-After": str(seconds)})

        name = self.server.users.verify(username, password)
        if name is None:
            for key in keys:
                limiter.record_failure(key)
            self.log_message("login FAILED for %r", username[:32])
            raise HttpError(401, "Invalid username or password.")

        for key in keys:
            limiter.record_success(key)
        uid = self.server.users.uid(name)
        token, expires = self.server.sessions.create(name, uid or "")
        self.log_message("login ok for %s", name)
        self._send_json(200, {"token": token, "username": name, "expires": expires})

    def _create_task(self, store: UserTasks, data: dict) -> None:
        fields = clean_task_fields(data, partial=False)
        task_id = data.get("id")
        if task_id is not None and (not isinstance(task_id, str) or not ID_RE.match(task_id)):
            raise ValidationError("Task id must be 8-32 lowercase hex characters.")
        index = data.get("index")
        if index is not None and (isinstance(index, bool) or not isinstance(index, int)):
            raise ValidationError("Index must be a whole number.")
        task = store.create(fields, task_id, index)
        self._send_json(201, {"task": asdict(task)})


class PlannerServer(ThreadingHTTPServer):
    daemon_threads = True      # one thread per connection; they die with the server
    request_queue_size = 64

    def __init__(self, address: tuple[str, int], users: UserStore, sessions: SessionStore,
                 registry: TaskRegistry, limiter: LoginRateLimiter, quiet: bool = False):
        self.users, self.sessions, self.registry = users, sessions, registry
        self.limiter, self.quiet = limiter, quiet
        super().__init__(address, Handler)

    def handle_error(self, request, client_address) -> None:
        # Failed TLS handshakes and dropped connections are routine; don't spam tracebacks.
        if isinstance(sys.exc_info()[1], (ssl.SSLError, ConnectionError, TimeoutError, socket.timeout)):
            return
        super().handle_error(request, client_address)


def build_server(host: str, port: int, data_dir: Path, cert: Optional[str] = None,
                 key: Optional[str] = None, quiet: bool = False) -> PlannerServer:
    data_dir = Path(data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    try:
        data_dir.chmod(0o700)
    except OSError:
        pass
    httpd = PlannerServer(
        (host, port),
        UserStore(data_dir / "users.json"),
        SessionStore(data_dir / "sessions.json"),
        TaskRegistry(data_dir / "tasks"),
        LoginRateLimiter(),
        quiet=quiet,
    )
    if cert:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(cert, key)
        httpd.socket = context.wrap_socket(httpd.socket, server_side=True,
                                           do_handshake_on_connect=False)
    return httpd


# ----------------------------------------------------------------------
# Command line
# ----------------------------------------------------------------------
def cmd_serve(args: argparse.Namespace) -> int:
    if bool(args.cert) != bool(args.key):
        print("Give both --cert and --key (or neither).", file=sys.stderr)
        return 2
    try:
        httpd = build_server(args.host, args.port, args.data_dir, args.cert, args.key)
    except (OSError, ssl.SSLError) as exc:
        print(f"Could not start the server: {exc}", file=sys.stderr)
        return 1

    scheme = "https" if args.cert else "http"
    print(f"Planner server listening on {scheme}://{args.host}:{args.port}")
    print(f"Data folder: {Path(args.data_dir).resolve()}")
    if not httpd.users.list_users():
        print("No users yet. Create one with:  python server.py adduser NAME")
    if not args.cert:
        warning = "WARNING: no TLS. Passwords and tasks travel unencrypted."
        if args.host not in ("127.0.0.1", "localhost", "::1"):
            warning += " Anyone on the network path can read them. Use --cert/--key or a VPN."
        print(warning, file=sys.stderr)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down.")
    finally:
        httpd.server_close()
    return 0


def _read_new_password() -> Optional[str]:
    first = getpass.getpass("Password: ")
    if first != getpass.getpass("Repeat password: "):
        print("The passwords didn't match.", file=sys.stderr)
        return None
    return first


def cmd_adduser(args: argparse.Namespace, users: UserStore) -> int:
    password = _read_new_password()
    if password is None:
        return 1
    try:
        name = users.add_user(args.username, password)
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 1
    print(f"Created user '{name}'.")
    return 0


def cmd_passwd(args: argparse.Namespace, users: UserStore) -> int:
    password = _read_new_password()
    if password is None:
        return 1
    try:
        users.set_password(args.username, password)
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 1
    print("Password changed. All of that user's existing logins were signed out.")
    return 0


def cmd_deluser(args: argparse.Namespace, users: UserStore) -> int:
    if users.delete_user(args.username):
        print("User removed (their tasks file is kept in the data folder).")
        return 0
    print("No such user.", file=sys.stderr)
    return 1


def cmd_import(args: argparse.Namespace, users: UserStore) -> int:
    name = normalize_username(args.username)
    if name is None or not users.exists(name):
        print("No such user. Create it first with: python server.py adduser NAME", file=sys.stderr)
        return 1
    source = Path(args.file)
    if not source.exists():
        print(f"File not found: {source}", file=sys.stderr)
        return 1
    tasks = JsonStorage(source).load()
    added = TaskRegistry(Path(args.data_dir) / "tasks").get(name).import_tasks(tasks)
    print(f"Imported {added} task(s) into '{name}'.")
    return 0


def main(argv: Optional[list[str]] = None) -> int:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--data-dir", default=str(DEFAULT_DATA_DIR),
                        help="where users, sessions and tasks are stored")

    parser = argparse.ArgumentParser(description="Planner server")
    sub = parser.add_subparsers(dest="command", required=True)

    serve = sub.add_parser("serve", parents=[common], help="run the server")
    serve.add_argument("--host", default="127.0.0.1",
                       help="address to listen on (use 0.0.0.0 to accept other computers)")
    serve.add_argument("--port", type=int, default=8765)
    serve.add_argument("--cert", help="TLS certificate file (PEM)")
    serve.add_argument("--key", help="TLS private key file (PEM)")

    for name, text in (("adduser", "create a user"), ("passwd", "change a password"),
                       ("deluser", "remove a user")):
        sub.add_parser(name, parents=[common], help=text).add_argument("username")
    sub.add_parser("listusers", parents=[common], help="list users")
    imp = sub.add_parser("import", parents=[common], help="import tasks from a local planner.json")
    imp.add_argument("username")
    imp.add_argument("file")

    args = parser.parse_args(argv)
    if args.command == "serve":
        return cmd_serve(args)

    users = UserStore(Path(args.data_dir) / "users.json")
    if args.command == "listusers":
        print("\n".join(users.list_users()) or "(no users)")
        return 0
    handlers = {"adduser": cmd_adduser, "passwd": cmd_passwd,
                "deluser": cmd_deluser, "import": cmd_import}
    return handlers[args.command](args, users)


if __name__ == "__main__":
    sys.exit(main())
