"""View model: owns the task list and does all slow work on background threads.

Threading design
----------------
* The UI thread calls commands (add_task, update_task, remove_task, ...).
  They return immediately after putting a job on a queue.
* One worker thread runs the jobs in order. It is the ONLY thread that talks
  to the backend (a local file or the server), so requests never overlap.
* With a server, a small sync thread wakes up every few seconds and queues a
  "sync" job, so changes made on your other computers show up here.
* Nothing but the UI thread touches Tk. The worker posts events to a queue,
  and the view calls pump() on the UI thread to receive them.

Events sent to the view
-----------------------
  "counts"        (shown, total)   how many tasks match the current view
  "tasks"         list[Task]       filtered + sorted copies, ready to draw
  "status"        str              a message for the status line
  "error"         str              a problem message
  "undo"          str | None       title of the task Undo would restore, or None
  "auth_required" str              the server no longer accepts our login
  "logged_out"    str              the user's log-out request finished
"""
from __future__ import annotations

import dataclasses
import queue
import threading
from datetime import date
from typing import Callable, Optional

from backend import AuthError, BackendError, NetworkError, TaskBackend
from model import Task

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
    def __init__(self, backend: TaskBackend, sync_interval: Optional[float] = None):
        self._backend = backend

        # Touched only by the worker thread, so none of this needs a lock:
        self._tasks: list[Task] = []
        self._undo_stack: list[tuple[int, Task]] = []   # (original index, task)
        self._filter = FILTERS[0]
        self._sort = SORTS[0]
        self._search = ""
        self._offline = False
        self._reconciling = False

        self._jobs: queue.Queue = queue.Queue()
        self._events: queue.Queue = queue.Queue()
        self._subscribers: list[Callable[[str, object], None]] = []
        self._stop = threading.Event()
        self._sync_pending = False

        self._worker = threading.Thread(target=self._run, name="planner-worker", daemon=True)
        self._worker.start()

        if sync_interval and backend.is_remote:
            self._sync_interval = sync_interval
            threading.Thread(target=self._sync_loop, name="planner-sync", daemon=True).start()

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

    def logout(self) -> None:
        self._jobs.put(self._do_logout)

    def shutdown(self) -> None:
        """Finish queued jobs (including saves), then stop the worker."""
        self._stop.set()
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
            except AuthError as exc:
                self._emit("auth_required", str(exc) or "Please log in again.")
            except NetworkError as exc:
                self._offline = True
                self._emit("error", str(exc))
            except BackendError as exc:
                self._emit("error", str(exc))
                self._reconcile()   # our copy may be out of date (e.g. task removed elsewhere)
            except Exception as exc:  # keep the worker alive no matter what
                self._emit("error", f"Something went wrong: {exc}")

    def _reconcile(self) -> None:
        if not self._reconciling:
            self._reconciling = True
            self._jobs.put(self._do_reconcile)

    def _do_reconcile(self) -> None:
        try:
            self._refresh()
        finally:
            self._reconciling = False

    def _find(self, task_id: str) -> Optional[tuple[int, Task]]:
        for index, task in enumerate(self._tasks):
            if task.id == task_id:
                return index, task
        return None

    def _do_load(self) -> None:
        self._tasks = self._backend.list_tasks()
        self._offline = False
        self._undo_stack.clear()
        self._emit("undo", None)
        self._publish(f"Loaded {len(self._tasks)} task(s).")

    def _do_add(self, title: str, due: Optional[str], priority: int, description: str) -> None:
        self._backend.add_task(Task(title=title, due=due, priority=priority, description=description))
        self._refresh("Saved.")

    def _do_update(self, task_id: str, title: str, due: Optional[str],
                   description: str, priority: int) -> None:
        self._backend.update_task(task_id, {
            "title": title, "due": due, "description": description, "priority": priority,
        })
        self._refresh("Task updated.")

    def _do_toggle(self, task_id: str) -> None:
        found = self._find(task_id)
        if found is None:               # someone removed it on another computer
            self._refresh()
            return
        # Send the wanted end state (not "flip it"), so a repeat can't undo itself.
        self._backend.update_task(task_id, {"done": not found[1].done})
        self._refresh("Saved.")

    def _do_remove(self, task_id: str) -> None:
        found = self._find(task_id)
        if found is None:
            self._refresh()
            return
        index, task = found
        self._backend.delete_task(task_id)
        self._undo_stack.append((index, task))
        del self._undo_stack[:-MAX_UNDO]          # keep only the most recent deletions
        self._emit("undo", task.title)
        self._refresh(f'Deleted "{task.title}".')

    def _do_undo(self) -> None:
        if not self._undo_stack:
            return
        index, task = self._undo_stack[-1]
        self._backend.add_task(task, index)       # same id, back in its old position
        self._undo_stack.pop()                    # only forget it once the restore worked
        self._emit("undo", self._undo_stack[-1][1].title if self._undo_stack else None)
        self._refresh(f'Restored "{task.title}".')

    def _do_set_view(self, filter_name: Optional[str], sort_name: Optional[str],
                     search: Optional[str]) -> None:
        if filter_name in FILTERS:
            self._filter = filter_name
        if sort_name in SORTS:
            self._sort = sort_name
        if search is not None:
            self._search = search
        self._publish()

    def _do_logout(self) -> None:
        self._backend.logout()
        self._emit("logged_out", "You have been signed out.")

    # ------------------------------------------------------------------
    # Syncing with the server
    # ------------------------------------------------------------------
    def _sync_loop(self) -> None:
        while not self._stop.wait(self._sync_interval):
            if not self._sync_pending:        # don't pile up jobs if the server is slow
                self._sync_pending = True
                self._jobs.put(self._do_sync)

    def _do_sync(self) -> None:
        try:
            try:
                tasks = self._backend.list_tasks()
            except NetworkError:
                if not self._offline:
                    self._offline = True
                    self._emit("status", "Offline: can't reach the server. Retrying...")
                return
            status = None
            if self._offline:
                self._offline = False
                status = "Back online."
            if tasks != self._tasks:          # only redraw when something actually changed
                self._tasks = tasks
                self._publish(status)
            elif status:
                self._emit("status", status)
        finally:
            self._sync_pending = False

    # ------------------------------------------------------------------
    def _refresh(self, status: Optional[str] = None) -> None:
        self._tasks = self._backend.list_tasks()
        self._offline = False
        self._publish(status)

    def _publish(self, status: Optional[str] = None) -> None:
        """Send the view filtered, sorted copies so it never touches our list."""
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
