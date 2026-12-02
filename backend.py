"""Where the tasks live: a local JSON file, or a planner server reached over HTTP(S).

The view model talks to either one through the same few methods, so the GUI
doesn't need to know which it has. All calls here may block (disk or network),
so the view model only makes them from its worker thread.
"""
from __future__ import annotations

import dataclasses
import json
import ssl
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, fields
from typing import Optional

from model import JsonStorage, Task, task_from_dict


class BackendError(Exception):
    """Something went wrong talking to the task store. The message is meant for the user."""


class AuthError(BackendError):
    """The server doesn't accept our login/session (any more)."""


class NetworkError(BackendError):
    """The server couldn't be reached."""


_EDITABLE_FIELDS = {f.name for f in fields(Task)} - {"id"}


class TaskBackend:
    is_remote = False

    def list_tasks(self) -> list[Task]:
        raise NotImplementedError

    def add_task(self, task: Task, index: Optional[int] = None) -> None:
        """Add a task. `index` puts it at a position (used to undo a delete)."""
        raise NotImplementedError

    def update_task(self, task_id: str, changes: dict) -> None:
        raise NotImplementedError

    def delete_task(self, task_id: str) -> None:
        raise NotImplementedError

    def logout(self) -> None:
        """End the session (remote only)."""


# ----------------------------------------------------------------------
# Local file
# ----------------------------------------------------------------------
class LocalBackend(TaskBackend):
    """The original single-computer mode: tasks live in a JSON file."""

    def __init__(self, storage: JsonStorage):
        self._storage = storage
        self._tasks: Optional[list[Task]] = None

    def _ensure_loaded(self) -> list[Task]:
        if self._tasks is None:
            self._tasks = self._storage.load()
        return self._tasks

    def list_tasks(self) -> list[Task]:
        return [dataclasses.replace(t) for t in self._ensure_loaded()]

    def add_task(self, task: Task, index: Optional[int] = None) -> None:
        tasks = self._ensure_loaded()
        item = dataclasses.replace(task)
        if index is None or not 0 <= index <= len(tasks):
            tasks.append(item)
        else:
            tasks.insert(index, item)
        self._storage.save(tasks)

    def update_task(self, task_id: str, changes: dict) -> None:
        for task in self._ensure_loaded():
            if task.id == task_id:
                for key, value in changes.items():
                    if key in _EDITABLE_FIELDS:
                        setattr(task, key, value)
                self._storage.save(self._tasks)
                return
        raise BackendError("That task no longer exists.")

    def delete_task(self, task_id: str) -> None:
        tasks = self._ensure_loaded()
        for i, task in enumerate(tasks):
            if task.id == task_id:
                del tasks[i]
                self._storage.save(tasks)
                return
        raise BackendError("That task no longer exists.")


# ----------------------------------------------------------------------
# Remote server
# ----------------------------------------------------------------------
class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Never follow redirects: they could send our login token to another host."""

    def redirect_request(self, *args, **kwargs):
        return None


class RemoteBackend(TaskBackend):
    is_remote = True

    def __init__(self, base_url: str, ca_file: Optional[str] = None,
                 token: Optional[str] = None, timeout: float = 10.0):
        base_url = base_url.strip().rstrip("/")
        parts = urllib.parse.urlsplit(base_url)
        if parts.scheme not in ("http", "https") or not parts.netloc:
            raise BackendError("The server address must start with http:// or https://")
        self.base_url = base_url
        self.token = token
        self.username: Optional[str] = None
        self._timeout = timeout

        handlers: list = [_NoRedirect]
        if parts.scheme == "https":
            try:
                # With a CA file, only that certificate is trusted (good for a self-signed server).
                context = ssl.create_default_context(cafile=ca_file or None)
            except (OSError, ssl.SSLError) as exc:
                raise BackendError(f"Can't use that certificate file: {exc}")
            handlers.append(urllib.request.HTTPSHandler(context=context))
        self._opener = urllib.request.build_opener(*handlers)

    # ---- HTTP plumbing -------------------------------------------------
    def _request(self, method: str, path: str, body: Optional[dict] = None, auth: bool = True) -> dict:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        request = urllib.request.Request(self.base_url + path, data=data, method=method)
        request.add_header("Accept", "application/json")
        if data is not None:
            request.add_header("Content-Type", "application/json")
        if auth and self.token:
            request.add_header("Authorization", f"Bearer {self.token}")
        try:
            with self._opener.open(request, timeout=self._timeout) as response:
                raw = response.read()
        except urllib.error.HTTPError as exc:
            message = self._error_message(exc)
            if exc.code == 401 and auth:
                raise AuthError(message)
            raise BackendError(message)
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, ssl.SSLError):
                raise NetworkError(
                    "Secure connection failed. If the server uses a self-signed certificate, "
                    f"choose its certificate file. ({exc.reason})")
            raise NetworkError(f"Can't reach the server: {exc.reason}")
        except (TimeoutError, OSError) as exc:
            raise NetworkError(f"Can't reach the server: {exc}")
        try:
            return json.loads(raw) if raw else {}
        except ValueError:
            raise BackendError("The server sent a reply this app can't read. Is the address right?")

    @staticmethod
    def _error_message(exc: urllib.error.HTTPError) -> str:
        try:
            message = json.loads(exc.read()).get("error")
            if isinstance(message, str) and message:
                return message
        except (ValueError, AttributeError, OSError):
            pass
        return f"The server returned an error ({exc.code})."

    # ---- session -------------------------------------------------------
    def login(self, username: str, password: str) -> None:
        data = self._request("POST", "/api/login",
                             {"username": username, "password": password}, auth=False)
        try:
            self.token, self.username = data["token"], data.get("username", username)
        except (KeyError, TypeError):
            raise BackendError("That doesn't look like a planner server.")

    def whoami(self) -> str:
        data = self._request("GET", "/api/me")
        try:
            return str(data["username"])
        except (KeyError, TypeError):
            raise BackendError("That doesn't look like a planner server.")

    def logout(self) -> None:
        try:
            if self.token:
                self._request("POST", "/api/logout")
        except BackendError:
            pass  # best effort: the token is forgotten locally either way
        self.token = None

    # ---- tasks ---------------------------------------------------------
    def list_tasks(self) -> list[Task]:
        data = self._request("GET", "/api/tasks")
        try:
            return [task_from_dict(d) for d in data["tasks"]]
        except (KeyError, TypeError, AttributeError):
            raise BackendError("The server sent task data this app can't read.")

    def add_task(self, task: Task, index: Optional[int] = None) -> None:
        body = asdict(task)
        if index is not None:
            body["index"] = index
        self._request("POST", "/api/tasks", body)

    def update_task(self, task_id: str, changes: dict) -> None:
        self._request("PATCH", f"/api/tasks/{urllib.parse.quote(task_id, safe='')}", changes)

    def delete_task(self, task_id: str) -> None:
        self._request("DELETE", f"/api/tasks/{urllib.parse.quote(task_id, safe='')}")
