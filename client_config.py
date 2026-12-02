"""Small settings file for the client app (server address, username, saved login).

It lives in your home folder and is readable only by you (mode 0600 on
macOS/Linux). The login token in it works like a house key: anyone who copies
the file can use your account until you log out, so don't share it.
The password itself is never saved.
"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

CONFIG_PATH = Path.home() / ".planner_client.json"


def load_config(path: Path = CONFIG_PATH) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def save_config(config: dict, path: Path = CONFIG_PATH) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")   # created with mode 0600
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(config, f, indent=2)
        os.replace(tmp, path)
        try:
            path.chmod(0o600)
        except OSError:
            pass  # not supported on every platform
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass
