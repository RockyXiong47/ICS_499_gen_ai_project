"""Planner client.

    python main.py            log in to a planner server (see server.py)
    python main.py --local    use a local planner.json instead, no server or login

Requires:  pip install customtkinter
"""
from __future__ import annotations

import argparse
from pathlib import Path
from typing import Optional

import customtkinter as ctk

from backend import AuthError, BackendError, LocalBackend, RemoteBackend
from client_config import load_config, save_config
from login_view import LoginWindow
from model import JsonStorage
from view import PlannerView
from viewmodel import PlannerViewModel

SYNC_SECONDS = 5   # how often to check the server for changes made on other computers


def restore_session(config: dict) -> tuple[Optional[RemoteBackend], str]:
    """Try the saved login. Returns (backend, "") on success, or (None, reason_to_show)."""
    url, token = config.get("server_url"), config.get("token")
    if not url or not token:
        return None, ""
    try:
        backend = RemoteBackend(url, config.get("ca_file") or None, token=token)
        backend.username = backend.whoami()
        return backend, ""
    except AuthError:
        config.pop("token", None)   # expired or revoked: it can never work again
        save_config(config)
        return None, "Your saved login has expired. Please log in again."
    except BackendError as exc:
        return None, str(exc)       # e.g. server offline: keep the token and try again next launch


def run_window(backend, username: Optional[str], sync_interval: Optional[float]) -> PlannerView:
    app = PlannerView(PlannerViewModel(backend, sync_interval=sync_interval), username=username)
    app.mainloop()
    return app


def main() -> None:
    parser = argparse.ArgumentParser(description="Planner client")
    parser.add_argument("--local", nargs="?", const="planner.json", metavar="FILE",
                        help="work offline with a local JSON file (default: planner.json)")
    args = parser.parse_args()

    ctk.set_appearance_mode("system")
    ctk.set_default_color_theme("blue")

    if args.local:
        path = Path(__file__).parent / args.local   # an absolute path stays as given
        run_window(LocalBackend(JsonStorage(path)), None, None)
        return

    config = load_config()
    message = ""
    while True:
        backend, note = restore_session(config)
        message = message or note

        if backend is None:
            login = LoginWindow(config, message)
            login.mainloop()
            message = ""
            backend = login.backend
            if backend is None:
                return  # the login window was closed
            config.update(server_url=login.server_url, username=backend.username,
                          ca_file=login.ca_file)
            if login.stay_signed_in:
                config["token"] = backend.token
            else:
                config.pop("token", None)
            save_config(config)

        app = run_window(backend, backend.username, SYNC_SECONDS)

        if not app.signed_out:
            if "token" not in config:
                backend.logout()   # "stay signed in" was off: end the session on the server too
            return
        config.pop("token", None)  # logged out, or the server stopped accepting the token
        save_config(config)
        message = app.sign_out_message


if __name__ == "__main__":
    main()
