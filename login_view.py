"""Login window. Shown before the planner when you aren't already signed in."""
from __future__ import annotations

import queue
import threading
from tkinter import filedialog
from typing import Optional
from urllib.parse import urlsplit

import customtkinter as ctk

from backend import BackendError, RemoteBackend

ERROR_RED = "#e5534b"
WARNING_AMBER = "#d69e2e"
MUTED = ("gray40", "gray60")


class LoginWindow(ctk.CTk):
    """After mainloop() returns, `backend` is a logged-in RemoteBackend, or None if the window was closed."""

    def __init__(self, config: dict, message: str = ""):
        super().__init__()
        self.title("Planner - Log in")
        self.geometry("460x600")
        self.resizable(False, False)

        self.backend: Optional[RemoteBackend] = None
        self.server_url = ""
        self.ca_file = ""
        self.stay_signed_in = True
        self._results: queue.Queue = queue.Queue()

        self.grid_columnconfigure(0, weight=1)
        pad = {"padx": 32, "sticky": "ew"}

        ctk.CTkLabel(self, text="Log in to your planner",
                     font=ctk.CTkFont(size=22, weight="bold")).grid(row=0, column=0, pady=(26, 6))
        self.message_label = ctk.CTkLabel(self, text=message, text_color=ERROR_RED,
                                          wraplength=390, justify="left")
        self.message_label.grid(row=1, column=0, **pad)

        ctk.CTkLabel(self, text="Server address", anchor="w").grid(row=2, column=0, pady=(10, 0), **pad)
        self.url_entry = ctk.CTkEntry(self, placeholder_text="https://192.168.1.50:8765")
        self.url_entry.insert(0, config.get("server_url", "https://"))
        self.url_entry.grid(row=3, column=0, pady=(2, 0), **pad)
        self.url_entry.bind("<KeyRelease>", self._update_warning)
        self.warning_label = ctk.CTkLabel(self, text="", text_color=WARNING_AMBER,
                                          wraplength=390, justify="left", anchor="w")
        self.warning_label.grid(row=4, column=0, **pad)

        ctk.CTkLabel(self, text="Username", anchor="w").grid(row=5, column=0, pady=(8, 0), **pad)
        self.username_entry = ctk.CTkEntry(self)
        self.username_entry.insert(0, config.get("username", ""))
        self.username_entry.grid(row=6, column=0, pady=(2, 0), **pad)

        ctk.CTkLabel(self, text="Password", anchor="w").grid(row=7, column=0, pady=(8, 0), **pad)
        self.password_entry = ctk.CTkEntry(self, show="*")
        self.password_entry.grid(row=8, column=0, pady=(2, 0), **pad)

        ctk.CTkLabel(self, text="Certificate file (only if the server uses a self-signed one)",
                     anchor="w", text_color=MUTED, wraplength=390, justify="left").grid(
            row=9, column=0, pady=(12, 0), **pad)
        cert_row = ctk.CTkFrame(self, fg_color="transparent")
        cert_row.grid(row=10, column=0, pady=(2, 0), **pad)
        cert_row.grid_columnconfigure(0, weight=1)
        self.ca_entry = ctk.CTkEntry(cert_row, placeholder_text="optional")
        self.ca_entry.insert(0, config.get("ca_file", ""))
        self.ca_entry.grid(row=0, column=0, sticky="ew")
        ctk.CTkButton(cert_row, text="Browse", width=70, command=self._browse).grid(
            row=0, column=1, padx=(6, 0))

        self.stay_var = ctk.BooleanVar(value=True)
        ctk.CTkCheckBox(self, text="Stay signed in on this computer",
                        variable=self.stay_var).grid(row=11, column=0, pady=(16, 0), **pad)

        self.login_button = ctk.CTkButton(self, text="Log in", command=self._login)
        self.login_button.grid(row=12, column=0, pady=(18, 0), **pad)

        for entry in (self.url_entry, self.username_entry, self.password_entry, self.ca_entry):
            entry.bind("<Return>", lambda _e: self._login())

        self._update_warning()
        (self.password_entry if self.username_entry.get() else self.username_entry).focus()

    # ------------------------------------------------------------------
    def _show(self, text: str) -> None:
        self.message_label.configure(text=text)

    def _update_warning(self, _event=None) -> None:
        url = self.url_entry.get().strip().lower()
        host = urlsplit(url).hostname or ""
        insecure = url.startswith("http://") and host not in ("localhost", "127.0.0.1", "::1")
        self.warning_label.configure(
            text="Not encrypted: your password and tasks could be read by others on the network. "
                 "Use https:// if you can." if insecure else "")

    def _browse(self) -> None:
        path = filedialog.askopenfilename(
            title="Server certificate",
            filetypes=[("Certificate", "*.pem *.crt *.cer"), ("All files", "*.*")])
        if path:
            self.ca_entry.delete(0, "end")
            self.ca_entry.insert(0, path)

    def _login(self) -> None:
        url = self.url_entry.get().strip()
        username = self.username_entry.get().strip()
        password = self.password_entry.get()
        ca_file = self.ca_entry.get().strip()
        if not url or not username or not password:
            self._show("Please fill in the server address, username and password.")
            return
        self.login_button.configure(state="disabled", text="Logging in...")
        self._show("")
        # Network calls can be slow, so they run off the UI thread.
        threading.Thread(target=self._attempt, args=(url, username, password, ca_file),
                         daemon=True).start()
        self.after(100, self._check_result)

    def _attempt(self, url: str, username: str, password: str, ca_file: str) -> None:
        try:
            backend = RemoteBackend(url, ca_file or None)
            backend.login(username, password)
            self._results.put(("ok", backend, url, ca_file))
        except BackendError as exc:
            self._results.put(("error", str(exc), url, ca_file))

    def _check_result(self) -> None:
        try:
            kind, value, url, ca_file = self._results.get_nowait()
        except queue.Empty:
            self.after(100, self._check_result)
            return
        if kind == "ok":
            self.backend = value
            self.server_url = url.strip().rstrip("/")
            self.ca_file = ca_file
            self.stay_signed_in = bool(self.stay_var.get())
            self.destroy()
        else:
            self._show(value)
            self.password_entry.delete(0, "end")
            self.login_button.configure(state="normal", text="Log in")
            self.password_entry.focus()
