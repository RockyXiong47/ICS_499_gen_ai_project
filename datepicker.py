"""A small popup for choosing a date with month / day / year dropdowns."""
from __future__ import annotations

import calendar
from datetime import date
from typing import Callable, Optional

import customtkinter as ctk

MONTHS = list(calendar.month_name)[1:]  # ["January", ..., "December"]


class DatePickerDialog(ctk.CTkToplevel):
    """Calls on_select("YYYY-MM-DD") when the user confirms, then closes."""

    def __init__(
        self,
        master,
        on_select: Callable[[str], None],
        initial: Optional[date] = None,
    ):
        super().__init__(master)
        self.title("Select a date")
        self.resizable(False, False)
        self._on_select = on_select

        today = date.today()
        initial = initial or today
        years = [str(y) for y in range(min(today.year - 1, initial.year),
                                       max(today.year + 10, initial.year) + 1)]

        self.month_var = ctk.StringVar(value=MONTHS[initial.month - 1])
        self.day_var = ctk.StringVar(value=str(initial.day))
        self.year_var = ctk.StringVar(value=str(initial.year))

        for col, text in enumerate(("Month", "Day", "Year")):
            ctk.CTkLabel(self, text=text, anchor="w").grid(
                row=0, column=col, padx=(14 if col == 0 else 6, 6), pady=(14, 0), sticky="w"
            )

        self.month_menu = ctk.CTkOptionMenu(
            self, values=MONTHS, variable=self.month_var, width=130, command=self._on_change
        )
        self.month_menu.grid(row=1, column=0, padx=(14, 6), pady=(2, 8))

        self.day_menu = ctk.CTkOptionMenu(
            self, values=["1"], variable=self.day_var, width=70, command=self._on_change
        )
        self.day_menu.grid(row=1, column=1, padx=6, pady=(2, 8))

        self.year_menu = ctk.CTkOptionMenu(
            self, values=years, variable=self.year_var, width=90, command=self._on_change
        )
        self.year_menu.grid(row=1, column=2, padx=(6, 14), pady=(2, 8))

        self.preview = ctk.CTkLabel(self, text="")
        self.preview.grid(row=2, column=0, columnspan=3, pady=(0, 8))

        buttons = ctk.CTkFrame(self, fg_color="transparent")
        buttons.grid(row=3, column=0, columnspan=3, padx=14, pady=(0, 14), sticky="ew")
        buttons.grid_columnconfigure(0, weight=1)
        ctk.CTkButton(buttons, text="Today", width=70, command=self._today).grid(row=0, column=0, sticky="w")
        ctk.CTkButton(
            buttons, text="Cancel", width=70, fg_color="gray40", hover_color="gray30",
            command=self.destroy,
        ).grid(row=0, column=1, padx=6)
        ctk.CTkButton(buttons, text="Select", width=70, command=self._select).grid(row=0, column=2)

        self.bind("<Return>", lambda _e: self._select())
        self.bind("<Escape>", lambda _e: self.destroy())

        self._on_change()          # fill the day list for the starting month/year
        self._center_on(master)
        self.transient(master)
        self.after(100, self._activate)  # CTkToplevel needs a short delay before grabbing focus

    # ------------------------------------------------------------------
    def _current(self) -> date:
        return date(int(self.year_var.get()),
                    MONTHS.index(self.month_var.get()) + 1,
                    int(self.day_var.get()))

    def _on_change(self, _value: str = "") -> None:
        """Keep the day list valid for the chosen month/year (e.g. Feb has 28 or 29)."""
        year = int(self.year_var.get())
        month = MONTHS.index(self.month_var.get()) + 1
        last_day = calendar.monthrange(year, month)[1]
        day = min(int(self.day_var.get()), last_day)
        self.day_menu.configure(values=[str(d) for d in range(1, last_day + 1)])
        self.day_var.set(str(day))
        d = self._current()
        self.preview.configure(text=f"{d:%A, %B} {d.day}, {d.year}")

    def _today(self) -> None:
        t = date.today()
        self.month_var.set(MONTHS[t.month - 1])
        self.year_var.set(str(t.year))
        self.day_var.set(str(t.day))
        self._on_change()

    def _select(self) -> None:
        self._on_select(self._current().isoformat())
        self.destroy()

    def _activate(self) -> None:
        self.lift()
        self.focus_force()
        try:
            self.grab_set()  # make it modal
        except Exception:
            pass

    def _center_on(self, parent) -> None:
        self.update_idletasks()
        w, h = self.winfo_reqwidth(), self.winfo_reqheight()
        x = parent.winfo_rootx() + (parent.winfo_width() - w) // 2
        y = parent.winfo_rooty() + (parent.winfo_height() - h) // 3
        self.geometry(f"+{max(x, 0)}+{max(y, 0)}")
