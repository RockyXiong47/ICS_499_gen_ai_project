"""View: the CustomTkinter window. It only talks to the view model."""
from __future__ import annotations

import tkinter
from datetime import date, timedelta
from typing import Optional

import customtkinter as ctk

from datepicker import DatePickerDialog
from editdialog import PRIORITY_NAMES, PRIORITY_VALUES, EditTaskDialog
from model import Task
from viewmodel import FILTERS, SORTS, PlannerViewModel

ERROR_RED = "#e5534b"
MUTED = ("gray40", "gray60")
PRIORITY_COLORS = {1: "#d64545", 2: "#b7791f", 3: "#3b82a0"}
DONE_BADGE = "#6b7280"

# Task list columns: (index, minimum width in pixels)
COL_DONE, COL_TASK, COL_PRIORITY, COL_DUE, COL_EDIT, COL_DELETE = range(6)
COLUMN_WIDTHS = {COL_DONE: 54, COL_PRIORITY: 84, COL_DUE: 104, COL_EDIT: 58, COL_DELETE: 42}
TITLE_WRAP = 300
DESCRIPTION_PREVIEW_CHARS = 140


def pretty_date(iso: str) -> str:
    """'2026-12-01' -> 'Today' / 'Tomorrow' / 'Dec 1, 2026'."""
    try:
        d = date.fromisoformat(iso)
    except ValueError:
        return iso
    today = date.today()
    if d == today:
        return "Today"
    if d == today + timedelta(days=1):
        return "Tomorrow"
    return f"{d:%b} {d.day}, {d.year}"


class PlannerView(ctk.CTk):
    def __init__(self, vm: PlannerViewModel, username: Optional[str] = None):
        super().__init__()
        self.vm = vm
        self.username = username   # None when running without a server
        self.title(f"Planner - {username}" if username else "Planner")
        self.geometry("740x800")
        self.minsize(660, 520)

        self._title_font = ctk.CTkFont(weight="bold")
        self._done_font = ctk.CTkFont(overstrike=True)
        self._small_font = ctk.CTkFont(size=12)
        self._header_font = ctk.CTkFont(size=12, weight="bold")
        self._picker = None
        self._editor = None
        self._total = 0
        self._last_search = ""
        self._closing = False
        self.signed_out = False          # main.py checks these after the window closes
        self.sign_out_message = ""

        self._build_ui()

        self.vm.subscribe(self._on_event)
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self._bind_shortcuts()
        self.after(50, self._poll)
        self.vm.load()  # read the JSON file on boot (on the worker thread)

    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)

        # --- row 0: add-task form ---
        form = ctk.CTkFrame(self)
        form.grid(row=0, column=0, padx=12, pady=(12, 6), sticky="ew")
        form.grid_columnconfigure(0, weight=1)

        self.title_entry = ctk.CTkEntry(form, placeholder_text="New task...")
        self.title_entry.grid(row=0, column=0, columnspan=3, padx=8, pady=(8, 4), sticky="ew")
        self.title_entry.bind("<Return>", lambda _e: self._add())

        self.description_entry = ctk.CTkEntry(form, placeholder_text="Description (optional)")
        self.description_entry.grid(row=1, column=0, columnspan=3, padx=8, pady=(0, 4), sticky="ew")
        self.description_entry.bind("<Return>", lambda _e: self._add())

        due_row = ctk.CTkFrame(form, fg_color="transparent")
        due_row.grid(row=2, column=0, padx=(8, 4), pady=(0, 8), sticky="w")

        # You can still type a date here directly...
        self.due_entry = ctk.CTkEntry(due_row, placeholder_text="Due (YYYY-MM-DD)", width=150)
        self.due_entry.grid(row=0, column=0)

        # ...or open the popup to pick month / day / year.
        ctk.CTkButton(due_row, text="Pick date", width=80, command=self._open_date_picker).grid(
            row=0, column=1, padx=(6, 0)
        )

        self.priority_menu = ctk.CTkOptionMenu(form, values=list(PRIORITY_VALUES), width=100)
        self.priority_menu.set("Medium")
        self.priority_menu.grid(row=2, column=1, padx=4, pady=(0, 8))

        ctk.CTkButton(form, text="Add", width=80, command=self._add).grid(
            row=2, column=2, padx=(4, 8), pady=(0, 8)
        )

        # --- row 1: filter tabs, search box, sort menu ---
        bar = ctk.CTkFrame(self, fg_color="transparent")
        bar.grid(row=1, column=0, padx=12, pady=(0, 4), sticky="ew")
        bar.grid_columnconfigure(0, weight=1)

        self.filter_buttons = ctk.CTkSegmentedButton(
            bar, values=list(FILTERS), command=lambda v: self.vm.set_view(filter_name=v)
        )
        self.filter_buttons.set(FILTERS[0])
        self.filter_buttons.grid(row=0, column=0, columnspan=3, sticky="ew", pady=(0, 6))

        self.search_entry = ctk.CTkEntry(bar, placeholder_text="Search tasks...")
        self.search_entry.grid(row=1, column=0, sticky="ew", padx=(0, 8))
        self.search_entry.bind("<KeyRelease>", self._on_search_key)

        ctk.CTkLabel(bar, text="Sort by").grid(row=1, column=1, padx=(0, 6))
        self.sort_menu = ctk.CTkOptionMenu(
            bar, values=list(SORTS), width=130, command=lambda v: self.vm.set_view(sort_name=v)
        )
        self.sort_menu.set(SORTS[0])
        self.sort_menu.grid(row=1, column=2)

        # --- row 2: the task list, laid out as columns ---
        self.task_list = ctk.CTkScrollableFrame(self)
        self.task_list.grid(row=2, column=0, padx=12, pady=6, sticky="nsew")
        for col in range(COL_DELETE + 1):
            if col == COL_TASK:
                self.task_list.grid_columnconfigure(col, weight=1)  # the Task column stretches
            else:
                self.task_list.grid_columnconfigure(col, minsize=COLUMN_WIDTHS[col])

        # --- row 3: status line, count, undo ---
        bottom = ctk.CTkFrame(self, fg_color="transparent")
        bottom.grid(row=3, column=0, padx=14, pady=(0, 10), sticky="ew")
        bottom.grid_columnconfigure(0, weight=1)

        self.status = ctk.CTkLabel(bottom, text="Loading...", anchor="w")
        self.status.grid(row=0, column=0, sticky="ew")

        self.count_label = ctk.CTkLabel(bottom, text="", anchor="e")
        self.count_label.grid(row=0, column=1, padx=(8, 0))

        self.undo_button = ctk.CTkButton(
            bottom, text="Undo delete", width=100, command=self.vm.undo_delete
        )
        self.undo_button.grid(row=0, column=2, padx=(8, 0))
        self.undo_button.grid_remove()  # hidden until something has been deleted

        if self.username:
            ctk.CTkLabel(bottom, text=f"Signed in as {self.username}", text_color=MUTED).grid(
                row=0, column=3, padx=(16, 0))
            self.logout_button = ctk.CTkButton(
                bottom, text="Log out", width=70, fg_color="gray40", hover_color="gray30",
                command=self._log_out)
            self.logout_button.grid(row=0, column=4, padx=(8, 0))

    def _bind_shortcuts(self) -> None:
        for sequence in ("<Control-z>", "<Command-z>"):
            try:
                self.bind(sequence, self._on_undo_shortcut)
            except tkinter.TclError:
                pass  # that modifier doesn't exist on this platform

    # ------------------------------------------------------------------
    # User actions -> view model
    # ------------------------------------------------------------------
    def _add(self) -> None:
        self.vm.add_task(
            self.title_entry.get(),
            self.due_entry.get(),
            PRIORITY_VALUES[self.priority_menu.get()],
            self.description_entry.get(),
        )
        self.title_entry.delete(0, "end")
        self.description_entry.delete(0, "end")
        self.due_entry.delete(0, "end")
        self.title_entry.focus()

    def _on_search_key(self, _event) -> None:
        text = self.search_entry.get()
        if text != self._last_search:  # ignore keys that didn't change the text
            self._last_search = text
            self.vm.set_view(search=text)

    def _on_undo_shortcut(self, _event) -> None:
        try:
            if isinstance(self.focus_get(), tkinter.Entry):
                return  # let Ctrl+Z belong to the text box while typing
        except (KeyError, tkinter.TclError):
            pass
        self.vm.undo_delete()

    def _open_date_picker(self) -> None:
        if self._picker is not None and self._picker.winfo_exists():
            self._picker.focus()
            return
        try:  # start on whatever was typed, if it's a valid date
            initial = date.fromisoformat(self.due_entry.get().strip())
        except ValueError:
            initial = None
        self._picker = DatePickerDialog(self, self._set_due, initial)

    def _set_due(self, iso_date: str) -> None:
        self.due_entry.delete(0, "end")
        self.due_entry.insert(0, iso_date)

    def _open_editor(self, task: Task) -> None:
        if self._editor is not None and self._editor.winfo_exists():
            self._editor.lift()
            self._editor.focus_force()
            return
        self._editor = EditTaskDialog(
            self,
            task,
            lambda title, due, description, priority, tid=task.id:
                self.vm.update_task(tid, title, due, description, priority),
        )

    # ------------------------------------------------------------------
    # View model -> UI (always runs on the Tk thread via _poll)
    # ------------------------------------------------------------------
    def _poll(self) -> None:
        self.vm.pump()
        if not self._closing:
            self.after(50, self._poll)

    def _on_event(self, kind: str, payload: object) -> None:
        if self._closing:
            return  # the window is going away; ignore anything still queued
        if kind == "auth_required":
            self._leave(str(payload))
        elif kind == "logged_out":
            self._leave(str(payload))
        elif kind == "tasks":
            self._render(payload)  # type: ignore[arg-type]
        elif kind == "counts":
            shown, total = payload  # type: ignore[misc]
            self._total = total
            noun = "task" if total == 1 else "tasks"
            self.count_label.configure(
                text=f"Showing {shown} of {total}" if shown != total else f"{total} {noun}"
            )
        elif kind == "status":
            self.status.configure(text=str(payload), text_color=("gray20", "gray80"))
        elif kind == "error":
            self.status.configure(text=str(payload), text_color=ERROR_RED)
        elif kind == "undo":
            if payload:
                self.undo_button.grid()
            else:
                self.undo_button.grid_remove()

    def _separator(self, row: int) -> None:
        ctk.CTkFrame(
            self.task_list, height=1, corner_radius=0, fg_color=("gray80", "gray28")
        ).grid(row=row, column=0, columnspan=COL_DELETE + 1, sticky="ew", pady=(2, 2))

    def _render(self, tasks: list[Task]) -> None:
        for child in self.task_list.winfo_children():
            child.destroy()

        if not tasks:
            message = "Nothing planned yet." if self._total == 0 else "No tasks match this view."
            ctk.CTkLabel(self.task_list, text=message).grid(
                row=0, column=0, columnspan=COL_DELETE + 1, pady=20
            )
            return

        # Column headings
        for col, text, anchor in (
            (COL_DONE, "Done", "center"),
            (COL_TASK, "Task", "w"),
            (COL_PRIORITY, "Priority", "center"),
            (COL_DUE, "Due", "w"),
        ):
            ctk.CTkLabel(
                self.task_list, text=text, font=self._header_font, anchor=anchor, text_color=MUTED
            ).grid(row=0, column=col, padx=6, pady=(2, 2), sticky="ew")
        self._separator(1)

        # One grid row per task, then a thin divider line
        for i, t in enumerate(tasks):
            row = 2 + 2 * i
            self._render_task_row(row, t)
            self._separator(row + 1)

    def _render_task_row(self, row: int, t: Task) -> None:
        # Done checkbox
        box = ctk.CTkCheckBox(
            self.task_list, text="", width=24,
            command=lambda tid=t.id: self.vm.toggle_done(tid),
        )
        if t.done:
            box.select()
        box.grid(row=row, column=COL_DONE, padx=(14, 0), pady=6)

        # Task column: title, with the description underneath
        cell = ctk.CTkFrame(self.task_list, fg_color="transparent")
        cell.grid(row=row, column=COL_TASK, padx=6, pady=4, sticky="w")
        ctk.CTkLabel(
            cell,
            text=t.title,
            font=self._done_font if t.done else self._title_font,
            text_color=("gray50", "gray55") if t.done else ("gray10", "gray90"),
            anchor="w", justify="left", wraplength=TITLE_WRAP,
        ).grid(row=0, column=0, sticky="w")

        description = t.description.strip()
        if description:
            preview = " ".join(description.split())  # collapse line breaks for the list
            if len(preview) > DESCRIPTION_PREVIEW_CHARS:
                preview = preview[: DESCRIPTION_PREVIEW_CHARS - 1] + "…"
            ctk.CTkLabel(
                cell, text=preview, font=self._small_font, text_color=MUTED,
                anchor="w", justify="left", wraplength=TITLE_WRAP,
            ).grid(row=1, column=0, sticky="w")

        # Priority column: a colored badge
        ctk.CTkLabel(
            self.task_list,
            text=PRIORITY_NAMES.get(t.priority, "Medium"),
            font=self._small_font, text_color="white",
            fg_color=DONE_BADGE if t.done else PRIORITY_COLORS.get(t.priority, PRIORITY_COLORS[2]),
            corner_radius=6, width=64, height=22,
        ).grid(row=row, column=COL_PRIORITY, padx=6, pady=4)

        # Due column
        if t.due:
            due_text = pretty_date(t.due)
            overdue = t.is_overdue()
        else:
            due_text, overdue = "—", False
        ctk.CTkLabel(
            self.task_list, text=due_text, anchor="w",
            font=self._small_font,
            text_color=ERROR_RED if overdue else MUTED,
        ).grid(row=row, column=COL_DUE, padx=6, pady=4, sticky="w")

        # Actions
        ctk.CTkButton(
            self.task_list, text="Edit", width=46,
            fg_color="transparent", border_width=1,
            text_color=("gray20", "gray80"), hover_color=("gray80", "gray30"),
            command=lambda task=t: self._open_editor(task),
        ).grid(row=row, column=COL_EDIT, padx=4, pady=4)

        ctk.CTkButton(
            self.task_list, text="✕", width=30,
            fg_color="transparent",
            text_color=("gray20", "gray80"), hover_color=("gray80", "gray30"),
            command=lambda tid=t.id: self.vm.remove_task(tid),
        ).grid(row=row, column=COL_DELETE, padx=(0, 6), pady=4)

    def _log_out(self) -> None:
        self.logout_button.configure(state="disabled")
        self.vm.logout()

    def _leave(self, message: str) -> None:
        """Close this window and tell main.py to show the login screen again."""
        self.signed_out = True
        self.sign_out_message = message
        self._on_close()

    def _on_close(self) -> None:
        if self._closing:
            return
        self._closing = True
        self.vm.shutdown()  # flush any queued saves before exiting
        self.destroy()
