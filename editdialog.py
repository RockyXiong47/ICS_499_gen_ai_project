"""Popup for editing an existing task (title, due date, priority, description)."""
from __future__ import annotations

from datetime import date
from typing import Callable

import customtkinter as ctk

from datepicker import DatePickerDialog
from model import Task
from viewmodel import check_fields

PRIORITY_VALUES = {"High": 1, "Medium": 2, "Low": 3}
PRIORITY_NAMES = {v: k for k, v in PRIORITY_VALUES.items()}


class EditTaskDialog(ctk.CTkToplevel):
    """Calls on_save(title, due, description, priority) when the user saves, then closes."""

    def __init__(self, master, task: Task, on_save: Callable[[str, str, str, int], None]):
        super().__init__(master)
        self.title("Edit task")
        self.resizable(False, False)
        self._on_save = on_save
        self._picker = None
        self.grid_columnconfigure(0, weight=1)

        # --- title ---
        ctk.CTkLabel(self, text="Title", anchor="w").grid(
            row=0, column=0, sticky="w", padx=16, pady=(16, 0))
        self.title_entry = ctk.CTkEntry(self, width=380)
        self.title_entry.insert(0, task.title)
        self.title_entry.grid(row=1, column=0, sticky="ew", padx=16, pady=(2, 8))

        # --- due date (typeable, plus the popup picker) and priority ---
        row = ctk.CTkFrame(self, fg_color="transparent")
        row.grid(row=2, column=0, sticky="w", padx=16, pady=(0, 8))
        ctk.CTkLabel(row, text="Due", anchor="w").grid(row=0, column=0, sticky="w")
        ctk.CTkLabel(row, text="Priority", anchor="w").grid(
            row=0, column=2, sticky="w", padx=(16, 0))

        self.due_entry = ctk.CTkEntry(row, width=130, placeholder_text="YYYY-MM-DD")
        if task.due:
            self.due_entry.insert(0, task.due)
        self.due_entry.grid(row=1, column=0)

        ctk.CTkButton(row, text="Pick date", width=80, command=self._open_date_picker).grid(
            row=1, column=1, padx=(6, 0))

        self.priority_menu = ctk.CTkOptionMenu(row, values=list(PRIORITY_VALUES), width=100)
        self.priority_menu.set(PRIORITY_NAMES.get(task.priority, "Medium"))
        self.priority_menu.grid(row=1, column=2, padx=(16, 0))

        # --- description ---
        ctk.CTkLabel(self, text="Description", anchor="w").grid(
            row=3, column=0, sticky="w", padx=16, pady=(4, 0))
        self.description_box = ctk.CTkTextbox(self, width=380, height=110)
        self.description_box.insert("1.0", task.description)
        self.description_box.grid(row=4, column=0, sticky="ew", padx=16, pady=(2, 4))

        # --- inline error + buttons ---
        self.error_label = ctk.CTkLabel(self, text="", text_color="#e5534b", anchor="w")
        self.error_label.grid(row=5, column=0, sticky="w", padx=16)

        buttons = ctk.CTkFrame(self, fg_color="transparent")
        buttons.grid(row=6, column=0, sticky="e", padx=16, pady=(4, 16))
        ctk.CTkButton(
            buttons, text="Cancel", width=80, fg_color="gray40", hover_color="gray30",
            command=self.destroy,
        ).grid(row=0, column=0, padx=(0, 6))
        ctk.CTkButton(buttons, text="Save", width=80, command=self._save).grid(row=0, column=1)

        # Enter saves from the single-line fields (Enter in Description still adds a new line).
        self.title_entry.bind("<Return>", lambda _e: self._save())
        self.due_entry.bind("<Return>", lambda _e: self._save())
        self.bind("<Escape>", lambda _e: self.destroy())

        self._center_on(master)
        self.transient(master)
        self.after(100, self._activate)  # CTkToplevel needs a short delay before taking focus

    # ------------------------------------------------------------------
    def _save(self) -> None:
        title = self.title_entry.get()
        due = self.due_entry.get()
        error, due_iso = check_fields(title, due)
        if error:
            self.error_label.configure(text=error)  # stay open so nothing typed is lost
            return
        self._on_save(
            title.strip(),
            due_iso or "",
            self.description_box.get("1.0", "end").strip(),
            PRIORITY_VALUES[self.priority_menu.get()],
        )
        self.destroy()

    def _open_date_picker(self) -> None:
        if self._picker is not None and self._picker.winfo_exists():
            self._picker.focus()
            return
        try:  # start on whatever is typed, if it's a valid date
            initial = date.fromisoformat(self.due_entry.get().strip())
        except ValueError:
            initial = None
        self._picker = DatePickerDialog(self, self._set_due, initial)

    def _set_due(self, iso_date: str) -> None:
        self.due_entry.delete(0, "end")
        self.due_entry.insert(0, iso_date)
        self.error_label.configure(text="")

    def _activate(self) -> None:
        self.lift()
        self.focus_force()
        self.title_entry.focus()

    def _center_on(self, parent) -> None:
        self.update_idletasks()
        w, h = self.winfo_reqwidth(), self.winfo_reqheight()
        x = parent.winfo_rootx() + (parent.winfo_width() - w) // 2
        y = parent.winfo_rooty() + (parent.winfo_height() - h) // 3
        self.geometry(f"+{max(x, 0)}+{max(y, 0)}")
