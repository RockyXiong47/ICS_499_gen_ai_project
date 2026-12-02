"""View: the CustomTkinter window. It only talks to the view model."""
from __future__ import annotations

import tkinter
from datetime import date

import customtkinter as ctk

from datepicker import DatePickerDialog
from editdialog import PRIORITY_NAMES, PRIORITY_VALUES, EditTaskDialog
from model import Task
from viewmodel import FILTERS, SORTS, PlannerViewModel

ERROR_RED = "#e5534b"


class PlannerView(ctk.CTk):
    def __init__(self, vm: PlannerViewModel):
        super().__init__()
        self.vm = vm
        self.title("Planner")
        self.geometry("620x760")
        self.minsize(540, 480)

        self._done_font = ctk.CTkFont(overstrike=True)
        self._small_font = ctk.CTkFont(size=11)
        self._picker = None
        self._editor = None
        self._total = 0
        self._last_search = ""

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

        due_row = ctk.CTkFrame(form, fg_color="transparent")
        due_row.grid(row=1, column=0, padx=(8, 4), pady=(0, 8), sticky="w")

        # You can still type a date here directly...
        self.due_entry = ctk.CTkEntry(due_row, placeholder_text="Due (YYYY-MM-DD)", width=150)
        self.due_entry.grid(row=0, column=0)

        # ...or open the popup to pick month / day / year.
        ctk.CTkButton(due_row, text="Pick date", width=80, command=self._open_date_picker).grid(
            row=0, column=1, padx=(6, 0)
        )

        self.priority_menu = ctk.CTkOptionMenu(form, values=list(PRIORITY_VALUES), width=100)
        self.priority_menu.set("Medium")
        self.priority_menu.grid(row=1, column=1, padx=4, pady=(0, 8))

        ctk.CTkButton(form, text="Add", width=80, command=self._add).grid(
            row=1, column=2, padx=(4, 8), pady=(0, 8)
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

        # --- row 2: the task list ---
        self.task_list = ctk.CTkScrollableFrame(self)
        self.task_list.grid(row=2, column=0, padx=12, pady=6, sticky="nsew")
        self.task_list.grid_columnconfigure(0, weight=1)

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
        )
        self.title_entry.delete(0, "end")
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
            lambda title, due, notes, priority, tid=task.id:
                self.vm.update_task(tid, title, due, notes, priority),
        )

    # ------------------------------------------------------------------
    # View model -> UI (always runs on the Tk thread via _poll)
    # ------------------------------------------------------------------
    def _poll(self) -> None:
        self.vm.pump()
        self.after(50, self._poll)

    def _on_event(self, kind: str, payload: object) -> None:
        if kind == "tasks":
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

    def _render(self, tasks: list[Task]) -> None:
        for child in self.task_list.winfo_children():
            child.destroy()

        if not tasks:
            message = "Nothing planned yet." if self._total == 0 else "No tasks match this view."
            ctk.CTkLabel(self.task_list, text=message).grid(pady=20)
            return

        for row, t in enumerate(tasks):
            item = ctk.CTkFrame(self.task_list, fg_color="transparent")
            item.grid(row=row, column=0, sticky="ew")
            item.grid_columnconfigure(0, weight=1)

            label = f"{t.title}   [{PRIORITY_NAMES.get(t.priority, 'Medium')}]"
            if t.due:
                label += f"   due {t.due}"

            # Only pass font / text_color when needed; passing None is not safe in CTk.
            style = {}
            if t.done:
                style["font"] = self._done_font
            if t.is_overdue():
                style["text_color"] = ERROR_RED

            notes = t.notes.strip()
            box = ctk.CTkCheckBox(
                item,
                text=label,
                command=lambda tid=t.id: self.vm.toggle_done(tid),
                **style,
            )
            if t.done:
                box.select()
            box.grid(row=0, column=0, padx=6, pady=(4, 0 if notes else 4), sticky="w")

            if notes:  # show the first line of the notes under the task
                first_line = notes.splitlines()[0]
                if len(first_line) > 70:
                    first_line = first_line[:69] + "…"
                ctk.CTkLabel(
                    item, text=first_line, font=self._small_font, anchor="w",
                    text_color=("gray40", "gray60"),
                ).grid(row=1, column=0, padx=(34, 6), pady=(0, 4), sticky="w")

            ctk.CTkButton(
                item, text="Edit", width=46,
                fg_color="transparent", border_width=1,
                text_color=("gray20", "gray80"), hover_color=("gray80", "gray30"),
                command=lambda task=t: self._open_editor(task),
            ).grid(row=0, column=1, rowspan=2, padx=4, pady=4)

            ctk.CTkButton(
                item, text="✕", width=30,
                fg_color="transparent",
                text_color=("gray20", "gray80"), hover_color=("gray80", "gray30"),
                command=lambda tid=t.id: self.vm.remove_task(tid),
            ).grid(row=0, column=2, rowspan=2, padx=(0, 6), pady=4)

    def _on_close(self) -> None:
        self.vm.shutdown()  # flush any queued saves before exiting
        self.destroy()
