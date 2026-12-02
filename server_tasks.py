"""Per-user task storage and validation for the planner server.

The server never trusts what a client sends: every field is checked here.
"""
from __future__ import annotations

import dataclasses
import re
import threading
from datetime import date
from pathlib import Path
from typing import Optional

from model import JsonStorage, Task

MAX_TITLE = 200
MAX_DESCRIPTION = 5000
MAX_TASKS = 5000
ID_RE = re.compile(r"^[0-9a-f]{8,32}$")
FIELD_NAMES = ("title", "due", "description", "priority", "done")


class ValidationError(ValueError):
    """The client sent something invalid (HTTP 400)."""


class NotFoundError(LookupError):
    """No such task (HTTP 404)."""


class ConflictError(Exception):
    """The request clashes with existing data (HTTP 409)."""


def clean_task_fields(data: dict, partial: bool) -> dict:
    """Validate task fields. partial=False is for creating (title required);
    partial=True is for updating (any non-empty subset of fields)."""
    allowed = set(FIELD_NAMES) | (set() if partial else {"id", "index"})
    unknown = set(data) - allowed
    if unknown:
        raise ValidationError(f"Unknown field(s): {', '.join(sorted(map(str, unknown)))}.")

    cleaned: dict = {}

    if "title" in data or not partial:
        title = data.get("title")
        if not isinstance(title, str) or not title.strip():
            raise ValidationError("Title is required.")
        title = title.strip()
        if len(title) > MAX_TITLE:
            raise ValidationError(f"Title must be at most {MAX_TITLE} characters.")
        cleaned["title"] = title

    if "due" in data:
        due = data["due"]
        if due is None or due == "":
            cleaned["due"] = None
        elif isinstance(due, str):
            try:
                cleaned["due"] = date.fromisoformat(due.strip()).isoformat()
            except ValueError:
                raise ValidationError("Due date must look like YYYY-MM-DD.")
        else:
            raise ValidationError("Due date must be text like YYYY-MM-DD, or null.")

    if "description" in data:
        description = data["description"]
        if not isinstance(description, str):
            raise ValidationError("Description must be text.")
        description = description.strip()
        if len(description) > MAX_DESCRIPTION:
            raise ValidationError(f"Description must be at most {MAX_DESCRIPTION} characters.")
        cleaned["description"] = description

    if "priority" in data:
        priority = data["priority"]
        if isinstance(priority, bool) or not isinstance(priority, int) or priority not in (1, 2, 3):
            raise ValidationError("Priority must be 1 (high), 2 (medium) or 3 (low).")
        cleaned["priority"] = priority

    if "done" in data:
        if not isinstance(data["done"], bool):
            raise ValidationError("Done must be true or false.")
        cleaned["done"] = data["done"]

    if partial and not cleaned:
        raise ValidationError("Nothing to update.")
    return cleaned


class UserTasks:
    """One user's task list, saved to its own JSON file. Safe to use from many threads."""

    def __init__(self, path: Path):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self._storage = JsonStorage(path)
        self._lock = threading.Lock()
        self._tasks: list[Task] = self._storage.load()

    def _save(self) -> None:
        self._storage.save(self._tasks)

    def list(self) -> list[Task]:
        with self._lock:
            return [dataclasses.replace(t) for t in self._tasks]

    def create(self, fields: dict, task_id: Optional[str] = None,
               index: Optional[int] = None) -> Task:
        """Add a task. task_id and index let a client restore a deleted task
        (undo) with its original id and position."""
        with self._lock:
            if len(self._tasks) >= MAX_TASKS:
                raise ValidationError(f"Task limit ({MAX_TASKS}) reached.")
            if task_id is not None and any(t.id == task_id for t in self._tasks):
                raise ConflictError("A task with that id already exists.")
            task = Task(**fields) if task_id is None else Task(**fields, id=task_id)
            if index is None or not 0 <= index <= len(self._tasks):
                self._tasks.append(task)
            else:
                self._tasks.insert(index, task)
            self._save()
            return dataclasses.replace(task)

    def update(self, task_id: str, fields: dict) -> Task:
        with self._lock:
            for task in self._tasks:
                if task.id == task_id:
                    for key, value in fields.items():
                        setattr(task, key, value)
                    self._save()
                    return dataclasses.replace(task)
        raise NotFoundError("That task no longer exists.")

    def delete(self, task_id: str) -> None:
        with self._lock:
            for i, task in enumerate(self._tasks):
                if task.id == task_id:
                    del self._tasks[i]
                    self._save()
                    return
        raise NotFoundError("That task no longer exists.")

    def import_tasks(self, tasks: list[Task]) -> int:
        """Append tasks from an old local file (used by the 'import' command)."""
        with self._lock:
            known = {t.id for t in self._tasks}
            added = 0
            for task in tasks:
                if task.id in known or len(self._tasks) >= MAX_TASKS:
                    continue
                self._tasks.append(task)
                known.add(task.id)
                added += 1
            self._save()
            return added


class TaskRegistry:
    """Hands out one UserTasks per username (names are pre-validated, so they're safe filenames)."""

    def __init__(self, directory: Path):
        self._dir = Path(directory)
        self._lock = threading.Lock()
        self._stores: dict[str, UserTasks] = {}

    def get(self, username: str) -> UserTasks:
        with self._lock:
            store = self._stores.get(username)
            if store is None:
                store = self._stores[username] = UserTasks(self._dir / f"{username}.json")
            return store
