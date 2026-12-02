"""View model: owns the task list and does all work on a background thread.

Threading design
----------------
* The UI thread calls commands (add_task, update_task, remove_task, ...).
  They return immediately after putting a job on a queue.
* One worker thread runs the jobs in order (so file saves never race each
  other), changes the task list, and saves to disk.
* The worker never touches Tk. It posts events to a second queue, and the
  view calls pump() on the UI thread to receive them.

Events sent to the view
-----------------------
  "counts"  (shown, total)        how many tasks match the current view
  "tasks"   list[Task]            filtered + sorted copies, ready to draw
  "status"  str                   a message for the status line
  "error"   str                   a problem message
  "undo"    str | None            title of the task Undo would restore, or None
"""
from __future__ import annotations

import dataclasses
import queue
import threading
from datetime import date
from typing import Callable, Optional

from model import JsonStorage, Task

FILTERS = ("All", "Today", "Upcoming", "Overdue", "Done")
SORTS = ("Due date", "Priority", "Title A-Z", "Newest first")
MAX_UNDO = 20


def check_fields(title: str, due: str) -> tuple[Optional[str], Optional[str]]:
    """Validate form input. Returns (error_message, normalized_due_date)."""
    if not title.strip():
        return "Please enter a task title.", None
    due = due.strip()
    if not due:
        return None, None
    try:
        return None, date.fromisoformat(due).isoformat()  # normalizes the format
    except ValueError:
        return "Due date must look like YYYY-MM-DD.", None


class PlannerViewModel:
    def __init__(self, storage: Optional[JsonStorage] = None):
        self._storage = storage or JsonStorage()
        self._tasks: list[Task] = []
        self._lock = threading.Lock()  # guards self._tasks

        # Touched only by the worker thread, so they need no lock:
        self._undo_stack: list[tuple[int, Task]] = []   # (original index, task)
        self._filter = FILTERS[0]
        self._sort = SORTS[0]
        self._search = ""

        self._jobs: queue.Queue = queue.Queue()
        self._events: queue.Queue = queue.Queue()
        self._subscribers: list[Callable[[str, object], None]] = []
        self._worker = threading.Thread(target=self._run, name="planner-worker", daemon=True)
        self._worker.start()

    # ------------------------------------------------------------------
    # Observer plumbing (UI thread)
    # ------------------------------------------------------------------
    def subscribe(self, callback: Callable[[str, object], None]) -> None:
        self._subscribers.append(callback)

    def pump(self) -> None:
        """Deliver pending events to subscribers. Call from the UI thread."""
        while True:
            try:
                kind, payload = self._events.get_nowait()
            except queue.Empty:
                return
            for cb in self._subscribers:
                cb(kind, payload)

    # ------------------------------------------------------------------
    # Commands (UI thread -> return immediately)
    # ------------------------------------------------------------------
    def load(self) -> None:
        self._jobs.put(self._do_load)

    def add_task(self, title: str, due: str = "", priority: int = 2,
                 description: str = "") -> None:
        error, due_iso = check_fields(title, due)
        if error:
            self._emit("error", error)
            return
        title, description = title.strip(), description.strip()
        self._jobs.put(lambda: self._do_add(title, due_iso, priority, description))

    def update_task(self, task_id: str, title: str, due: str, description: str,
                    priority: int) -> None:
        error, due_iso = check_fields(title, due)
        if error:
            self._emit("error", error)
            return
        title, description = title.strip(), description.strip()
        self._jobs.put(lambda: self._do_update(task_id, title, due_iso, description, priority))

    def toggle_done(self, task_id: str) -> None:
        self._jobs.put(lambda: self._do_toggle(task_id))

    def remove_task(self, task_id: str) -> None:
        self._jobs.put(lambda: self._do_remove(task_id))

    def undo_delete(self) -> None:
        self._jobs.put(self._do_undo)

    def set_view(
        self,
        filter_name: Optional[str] = None,
        sort_name: Optional[str] = None,
        search: Optional[str] = None,
    ) -> None:
        """Change what the list shows. Pass only the parts that changed."""
        self._jobs.put(lambda: self._do_set_view(filter_name, sort_name, search))

    def shutdown(self) -> None:
        """Finish queued jobs (including saves), then stop the worker."""
        self._jobs.put(None)
        self._worker.join(timeout=5)

    # ------------------------------------------------------------------
    # Worker thread
    # ------------------------------------------------------------------
    def _run(self) -> None:
        while True:
            job = self._jobs.get()
            if job is None:
                return
            try:
                job()
            except Exception as exc:  # keep the worker alive no matter what
                self._emit("error", f"Something went wrong: {exc}")

    def _do_load(self) -> None:
        loaded = self._storage.load()
        with self._lock:
            self._tasks = loaded
        self._undo_stack.clear()
        self._emit("undo", None)
        self._publish(f"Loaded {len(loaded)} task(s).")

    def _do_add(self, title: str, due: Optional[str], priority: int, description: str) -> None:
        with self._lock:
            self._tasks.append(Task(title=title, due=due, priority=priority, description=description))
        self._save_and_publish()

    def _do_update(self, task_id: str, title: str, due: Optional[str],
                   description: str, priority: int) -> None:
        with self._lock:
            for t in self._tasks:
                if t.id == task_id:
                    t.title, t.due, t.description, t.priority = title, due, description, priority
        self._save_and_publish("Task updated.")

    def _do_toggle(self, task_id: str) -> None:
        with self._lock:
            for t in self._tasks:
                if t.id == task_id:
                    t.done = not t.done
        self._save_and_publish()

    def _do_remove(self, task_id: str) -> None:
        removed: Optional[tuple[int, Task]] = None
        with self._lock:
            for index, t in enumerate(self._tasks):
                if t.id == task_id:
                    removed = (index, self._tasks.pop(index))
                    break
        if removed is None:
            return
        self._undo_stack.append(removed)
        del self._undo_stack[:-MAX_UNDO]          # keep only the most recent deletions
        self._emit("undo", removed[1].title)
        self._save_and_publish(f'Deleted "{removed[1].title}".')

    def _do_undo(self) -> None:
        if not self._undo_stack:
            return
        index, task = self._undo_stack.pop()
        with self._lock:
            self._tasks.insert(min(index, len(self._tasks)), task)  # back where it was
        self._emit("undo", self._undo_stack[-1][1].title if self._undo_stack else None)
        self._save_and_publish(f'Restored "{task.title}".')

    def _do_set_view(self, filter_name: Optional[str], sort_name: Optional[str],
                     search: Optional[str]) -> None:
        if filter_name in FILTERS:
            self._filter = filter_name
        if sort_name in SORTS:
            self._sort = sort_name
        if search is not None:
            self._search = search
        self._publish()

    # ------------------------------------------------------------------
    def _save_and_publish(self, status: str = "Saved.") -> None:
        with self._lock:
            snapshot = list(self._tasks)
        self._storage.save(snapshot)
        self._publish(status)

    def _publish(self, status: Optional[str] = None) -> None:
        """Send the view filtered, sorted copies so it never touches shared state."""
        with self._lock:
            everything = [dataclasses.replace(t) for t in self._tasks]
        visible = self._apply_view(everything)
        self._emit("counts", (len(visible), len(everything)))
        self._emit("tasks", visible)
        if status is not None:
            self._emit("status", status)

    def _apply_view(self, tasks: list[Task]) -> list[Task]:
        today = date.today().isoformat()

        def keep(t: Task) -> bool:
            if self._filter == "Today":
                return t.due == today and not t.done
            if self._filter == "Upcoming":
                return bool(t.due) and t.due > today and not t.done
            if self._filter == "Overdue":
                return t.is_overdue()
            if self._filter == "Done":
                return t.done
            return True

        needle = self._search.strip().lower()
        items = [
            t for t in tasks
            if keep(t) and (not needle or needle in t.title.lower() or needle in t.description.lower())
        ]

        far_future = "9999-12-31"
        # Finished tasks always sink to the bottom; the sort mode orders within each group.
        if self._sort == "Priority":
            items.sort(key=lambda t: (t.done, t.priority, t.due or far_future))
        elif self._sort == "Title A-Z":
            items.sort(key=lambda t: (t.done, t.title.lower()))
        elif self._sort == "Newest first":
            items.reverse()                       # list order is creation order
            items.sort(key=lambda t: t.done)      # stable, so newest-first is kept
        else:  # "Due date"
            items.sort(key=lambda t: (t.done, t.due or far_future, t.priority))
        return items

    def _emit(self, kind: str, payload: object) -> None:
        self._events.put((kind, payload))
