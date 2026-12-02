# Planner: server + client apps

One computer runs the **server** and keeps everyone's tasks. Your other
computers run the **client** app, log in, and see the same tasks.

```
 laptop (client) ──┐
 desktop (client) ─┼── https ──►  server computer  ──►  server_data/tasks/<user>.json
 another PC ───────┘
```

## Which files go where

| Computer | Files needed |
|---|---|
| Server | `server.py`, `server_auth.py`, `server_tasks.py`, `model.py`, `make_cert.py` (Python 3.9+; nothing to install to run it, `make_cert.py` needs `pip install cryptography` once) |
| Each client | `main.py`, `view.py`, `viewmodel.py`, `backend.py`, `model.py`, `datepicker.py`, `editdialog.py`, `login_view.py`, `client_config.py` (+ `pip install customtkinter`) |

## 1. Set up the server

```bash
# create your account (asks for a password; at least 8 characters)
python server.py adduser alice

# optional: bring over tasks from the old single-computer version
python server.py import alice planner.json
```

### Turn on encryption (strongly recommended)

Without TLS, your password and tasks travel as plain text. Make a certificate
once, listing the server's LAN IP and/or hostname (this works the same on
Windows, macOS and Linux, and needs no `openssl`):

```
pip install cryptography
python make_cert.py 192.168.1.50 myserver.local
```

Keep `key.pem` on the server only. Copy `cert.pem` to each client computer.
To find the server's LAN IP on Windows, run `ipconfig` and look for "IPv4 Address".
Type each command on **one line** (the `\` line breaks you see in many
online examples don't work in PowerShell).

### Start it

```bash
python server.py serve --host 0.0.0.0 --port 8765 --cert cert.pem --key key.pem
```

`--host 0.0.0.0` lets other computers connect (the default, `127.0.0.1`, only
accepts the server computer itself). Allow port 8765 through the server's
firewall for your home network only.

Other commands: `passwd NAME` (change a password, signs that user out
everywhere), `deluser NAME`, `listusers`. Add more accounts any time; there is
no public sign-up, only whoever can run `server.py` can create users.

## 2. Use a client computer

```bash
pip install customtkinter
python main.py
```

Enter the server address (`https://192.168.1.50:8765`), your username and
password. If you made a self-signed certificate, pick `cert.pem` under
"Certificate file". Leave **Stay signed in** ticked to skip the login next
time; **Log out** ends the session on the server and forgets it locally.

`python main.py --local` still works with a local `planner.json` and no server.

## Running everything in PyCharm

**Try it on one computer first, with no certificate.** Run the server and one
client on the same machine and connect to `http://127.0.0.1:8765` (the login
window only warns about `http://` for addresses other than this computer).

1. Install packages: PyCharm → Settings → Python Interpreter → `+` →
   `customtkinter` (and `cryptography` if you'll make a certificate). Or in
   the PyCharm Terminal: `pip install customtkinter cryptography`.
2. **Run → Edit Configurations → `+` → Python.** Make one configuration per
   job. Set *Working directory* to the planner folder for all of them:

   | Name | Script | Parameters |
   |---|---|---|
   | Server | `server.py` | `serve --host 0.0.0.0 --port 8765` |
   | Add user | `server.py` | `adduser alice` |
   | Client | `main.py` | *(none)* |

   For **Add user**, tick *Emulate terminal in output console* (under
   *Modify options*), otherwise PyCharm can't hide the password prompt.
3. Run **Add user** once, then **Server** (it keeps running in its own tab),
   then **Client** and log in with `http://127.0.0.1:8765`.
4. For real use over your network, add `--cert cert.pem --key key.pem` to the
   Server parameters (after running `make_cert.py`), and use
   `https://<server-ip>:8765` in the clients.

## How it behaves

- Changes sync automatically: each client checks the server every 5 seconds.
- A login stays valid for 30 days since you last used it, and it survives
  server restarts.
- If the server is unreachable the status line says **Offline** and the app
  keeps retrying; nothing is lost that's already on the server.
- If two computers edit the same task at the same moment, the last save wins.

## Security notes

- Passwords are stored only as salted scrypt hashes; login tokens only as
  SHA-256 digests. After 5 wrong passwords a user/IP is locked out for 60 s.
- The client's saved login lives in `~/.planner_client.json` (owner-only
  permissions). Treat it like a key: whoever copies it can use your account
  until you log out.
- Prefer a home network or a VPN (WireGuard, Tailscale) over opening the port
  to the internet. If you do expose it, keep TLS on and use a long password.
- Back up the `server_data` folder: it holds users and all tasks.

## Tests

```bash
python -m unittest -v test_planner_server
```
