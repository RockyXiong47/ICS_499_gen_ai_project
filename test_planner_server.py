"""Tests for the planner server and its client code. Run:  python -m unittest -v test_planner_server"""
from __future__ import annotations

import http.client
import json
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path

from backend import AuthError, BackendError, NetworkError, RemoteBackend
from model import Task
from server import build_server
from viewmodel import PlannerViewModel

PASSWORD = "correct horse"


def wait_for(condition, timeout: float = 5.0) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        if condition():
            return True
        time.sleep(0.05)
    return False


class ServerTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self._tmp.name)
        self.httpd = None
        self.start_server()
        self.users.add_user("alice", PASSWORD)
        self.users.add_user("bob", PASSWORD)

    def tearDown(self) -> None:
        self.stop_server()
        self._tmp.cleanup()

    def start_server(self, **kwargs) -> None:
        self.httpd = build_server("127.0.0.1", 0, self.data_dir, quiet=True, **kwargs)
        self.users = self.httpd.users
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        scheme = "https" if kwargs.get("cert") else "http"
        self.url = f"{scheme}://127.0.0.1:{self.httpd.server_address[1]}"

    def stop_server(self) -> None:
        if self.httpd is not None:
            self.httpd.shutdown()
            self.httpd.server_close()
            self.httpd = None

    def login(self, name: str = "alice", password: str = PASSWORD) -> RemoteBackend:
        backend = RemoteBackend(self.url)
        backend.login(name, password)
        return backend


class AuthTests(ServerTestCase):
    def test_health_needs_no_login(self):
        self.assertEqual(RemoteBackend(self.url)._request("GET", "/api/health", auth=False), {"ok": True})

    def test_tasks_require_login(self):
        with self.assertRaises(AuthError):
            RemoteBackend(self.url).list_tasks()
        with self.assertRaises(AuthError):
            RemoteBackend(self.url, token="not-a-real-token").list_tasks()

    def test_wrong_password_and_unknown_user_look_the_same(self):
        for name, password in (("alice", "wrong password"), ("nobody", PASSWORD)):
            with self.assertRaises(BackendError) as ctx:
                RemoteBackend(self.url).login(name, password)
            self.assertNotIsInstance(ctx.exception, AuthError)
            self.assertEqual(str(ctx.exception), "Invalid username or password.")

    def test_login_is_case_insensitive_for_username(self):
        self.assertEqual(self.login("ALICE").whoami(), "alice")

    def test_logout_revokes_the_token(self):
        backend = self.login()
        token = backend.token
        backend.logout()
        with self.assertRaises(AuthError):
            RemoteBackend(self.url, token=token).list_tasks()

    def test_rate_limit_locks_out_after_repeated_failures(self):
        for _ in range(5):
            with self.assertRaises(BackendError):
                RemoteBackend(self.url).login("alice", "nope nope nope")
        with self.assertRaises(BackendError) as ctx:
            RemoteBackend(self.url).login("alice", PASSWORD)   # even the right password is refused now
        self.assertIn("Too many", str(ctx.exception))

    def test_changing_a_password_signs_out_existing_sessions(self):
        backend = self.login()
        self.users.set_password("alice", "a brand new password")
        with self.assertRaises(AuthError):
            backend.list_tasks()
        self.login("alice", "a brand new password")

    def test_deleting_and_recreating_a_user_does_not_revive_old_tokens(self):
        backend = self.login()
        self.users.delete_user("alice")
        with self.assertRaises(AuthError):
            backend.list_tasks()
        self.users.add_user("alice", PASSWORD)
        with self.assertRaises(AuthError):
            backend.list_tasks()

    def test_sessions_survive_a_server_restart(self):
        token = self.login().token
        self.stop_server()
        self.start_server()
        self.assertEqual(RemoteBackend(self.url, token=token).whoami(), "alice")

    def test_stored_sessions_and_passwords_are_not_plaintext(self):
        backend = self.login()
        sessions = (self.data_dir / "sessions.json").read_text()
        users = (self.data_dir / "users.json").read_text()
        self.assertNotIn(backend.token, sessions)
        self.assertNotIn(PASSWORD, users)


class TaskTests(ServerTestCase):
    def test_crud_and_undo_position(self):
        backend = self.login()
        first, second, third = (Task(title=t) for t in ("one", "two", "three"))
        for task in (first, second, third):
            backend.add_task(task)
        backend.update_task(second.id, {"title": "two!", "done": True, "priority": 1,
                                        "description": "details", "due": "2026-12-25"})
        tasks = backend.list_tasks()
        self.assertEqual([t.title for t in tasks], ["one", "two!", "three"])
        self.assertEqual((tasks[1].done, tasks[1].priority, tasks[1].description, tasks[1].due),
                         (True, 1, "details", "2026-12-25"))
        backend.delete_task(second.id)
        self.assertEqual([t.title for t in backend.list_tasks()], ["one", "three"])
        backend.add_task(tasks[1], index=1)    # undo: same id, same position
        restored = backend.list_tasks()
        self.assertEqual([t.title for t in restored], ["one", "two!", "three"])
        self.assertEqual(restored[1].id, second.id)

    def test_each_user_only_sees_their_own_tasks(self):
        alice, bob = self.login("alice"), self.login("bob")
        alice.add_task(Task(title="alice's secret"))
        self.assertEqual(bob.list_tasks(), [])
        self.assertEqual(len(alice.list_tasks()), 1)

    def test_two_computers_share_one_account(self):
        laptop, desktop = self.login(), self.login()
        laptop.add_task(Task(title="from the laptop"))
        self.assertEqual([t.title for t in desktop.list_tasks()], ["from the laptop"])

    def test_cannot_touch_another_users_task_by_id(self):
        alice, bob = self.login("alice"), self.login("bob")
        task = Task(title="mine")
        alice.add_task(task)
        with self.assertRaises(BackendError):
            bob.update_task(task.id, {"title": "hijacked"})
        with self.assertRaises(BackendError):
            bob.delete_task(task.id)
        self.assertEqual(alice.list_tasks()[0].title, "mine")

    def test_validation_rejects_bad_input(self):
        backend = self.login()
        bad_bodies = [
            {"title": ""},
            {"title": "x" * 201},
            {"title": "ok", "priority": 9},
            {"title": "ok", "priority": True},
            {"title": "ok", "due": "tomorrow"},
            {"title": "ok", "done": "yes"},
            {"title": "ok", "surprise": 1},
            {"title": "ok", "id": "../../etc"},
            {"title": "ok", "index": "first"},
        ]
        for body in bad_bodies:
            with self.assertRaises(BackendError, msg=str(body)):
                backend._request("POST", "/api/tasks", body)
        self.assertEqual(backend.list_tasks(), [])

    def test_odd_task_ids_in_the_url_are_just_not_found(self):
        backend = self.login()
        for bad_id in ("../../users", "..%2F..%2Fusers", "nope"):
            with self.assertRaises(BackendError):
                backend.update_task(bad_id, {"title": "x"})
        self.assertTrue((self.data_dir / "users.json").exists())

    def test_oversized_body_is_refused(self):
        host, port = self.url.split("//")[1].split(":")
        conn = http.client.HTTPConnection(host, int(port), timeout=5)
        conn.request("POST", "/api/login", body=b"x" * 200_000,
                     headers={"Content-Type": "application/json"})
        self.assertEqual(conn.getresponse().status, 413)

    def test_many_computers_adding_at_once(self):
        token = self.login().token
        errors = []

        def worker():
            try:
                backend = RemoteBackend(self.url, token=token)
                for i in range(10):
                    backend.add_task(Task(title=f"t{i}"))
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

        threads = [threading.Thread(target=worker) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        tasks = RemoteBackend(self.url, token=token).list_tasks()
        self.assertEqual(len(tasks), 80)
        self.assertEqual(len({t.id for t in tasks}), 80)
        saved = json.loads((self.data_dir / "tasks" / "alice.json").read_text())
        self.assertEqual(len(saved), 80)


class SyncTests(ServerTestCase):
    """The view model of one computer should see what another computer does."""

    def make_vm(self, backend):
        vm = PlannerViewModel(backend, sync_interval=0.2)
        events = []
        vm.subscribe(lambda kind, payload: events.append((kind, payload)))
        self.addCleanup(vm.shutdown)
        return vm, events

    @staticmethod
    def titles(events) -> list:
        shown = [p for k, p in events if k == "tasks"]
        return [t.title for t in shown[-1]] if shown else []

    def test_changes_on_one_computer_appear_on_the_other(self):
        vm_a, events_a = self.make_vm(self.login())
        vm_b, events_b = self.make_vm(self.login())
        for vm in (vm_a, vm_b):
            vm.load()

        vm_a.add_task("written on computer A", "", 1, "from A")
        self.assertTrue(wait_for(lambda: (vm_a.pump(), self.titles(events_a))[1] == ["written on computer A"]))
        self.assertTrue(wait_for(lambda: (vm_b.pump(), self.titles(events_b))[1] == ["written on computer A"]))

        vm_b.remove_task([t for t in [p for k, p in events_b if k == "tasks"][-1]][0].id)
        self.assertTrue(wait_for(lambda: (vm_a.pump(), self.titles(events_a))[1] == []))

    def test_undo_delete_through_the_server(self):
        vm, events = self.make_vm(self.login())
        vm.load()
        for name in ("first", "second", "third"):
            vm.add_task(name)
        self.assertTrue(wait_for(lambda: (vm.pump(), len(self.titles(events)))[1] == 3))
        second = [t for t in [p for k, p in events if k == "tasks"][-1] if t.title == "second"][0]
        vm.set_view(sort_name="Newest first")
        vm.remove_task(second.id)
        self.assertTrue(wait_for(lambda: (vm.pump(), len(self.titles(events)))[1] == 2))
        vm.undo_delete()
        self.assertTrue(wait_for(lambda: (vm.pump(), len(self.titles(events)))[1] == 3))
        self.assertEqual(self.titles(events), ["third", "second", "first"])

    def test_view_model_reports_when_the_session_is_revoked(self):
        backend = self.login()
        vm, events = self.make_vm(backend)
        vm.load()
        self.assertTrue(wait_for(lambda: (vm.pump(), any(k == "counts" for k, _ in events))[1]))
        RemoteBackend(self.url, token=backend.token).logout()     # e.g. logged out from another computer
        self.assertTrue(wait_for(lambda: (vm.pump(), any(k == "auth_required" for k, _ in events))[1]))

    def test_view_model_survives_the_server_going_away_and_coming_back(self):
        backend = self.login()
        token = backend.token
        vm, events = self.make_vm(backend)
        vm.load()
        vm.add_task("keep me")
        self.assertTrue(wait_for(lambda: (vm.pump(), self.titles(events))[1] == ["keep me"]))
        port = self.httpd.server_address[1]
        self.stop_server()
        self.assertTrue(wait_for(lambda: (vm.pump(), any("Offline" in str(p) for k, p in events if k == "status"))[1]))
        self.httpd = build_server("127.0.0.1", port, self.data_dir, quiet=True)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.assertTrue(wait_for(lambda: (vm.pump(), any("Back online" in str(p) for k, p in events if k == "status"))[1], 8))
        self.assertEqual(RemoteBackend(self.url, token=token).list_tasks()[0].title, "keep me")


@unittest.skipUnless(shutil.which("openssl"), "openssl command not available")
class TlsTests(ServerTestCase):
    def setUp(self) -> None:
        self._certs = tempfile.TemporaryDirectory()
        self.addCleanup(self._certs.cleanup)
        certs = Path(self._certs.name)
        self.cert, self.key = str(certs / "cert.pem"), str(certs / "key.pem")
        subprocess.run(
            ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", self.key,
             "-out", self.cert, "-days", "2", "-subj", "/CN=planner",
             "-addext", "subjectAltName=IP:127.0.0.1,DNS:localhost"],
            check=True, capture_output=True)
        self._tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self._tmp.name)
        self.httpd = None
        self.start_server(cert=self.cert, key=self.key)
        self.users.add_user("alice", PASSWORD)

    def test_trusted_self_signed_certificate_works(self):
        backend = RemoteBackend(self.url, ca_file=self.cert)
        backend.login("alice", PASSWORD)
        backend.add_task(Task(title="over TLS"))
        self.assertEqual(backend.list_tasks()[0].title, "over TLS")

    def test_untrusted_certificate_is_refused_with_a_helpful_message(self):
        with self.assertRaises(NetworkError) as ctx:
            RemoteBackend(self.url).login("alice", PASSWORD)
        self.assertIn("certificate", str(ctx.exception).lower())

    def test_plain_http_to_a_tls_port_fails_cleanly(self):
        with self.assertRaises(BackendError):
            RemoteBackend(self.url.replace("https://", "http://")).login("alice", PASSWORD)


try:
    import make_cert
except SystemExit:            # the 'cryptography' package isn't installed
    make_cert = None


@unittest.skipIf(make_cert is None, "cryptography package not installed")
class MakeCertTests(ServerTestCase):
    """Certificates from make_cert.py (no openssl needed) must work with the server and client."""

    def setUp(self) -> None:
        self._certs = tempfile.TemporaryDirectory()
        self.addCleanup(self._certs.cleanup)
        cert_pem, key_pem = make_cert.make_certificate(["192.168.1.50", "myserver.local"])
        self.cert = Path(self._certs.name) / "cert.pem"
        self.key = Path(self._certs.name) / "key.pem"
        self.cert.write_bytes(cert_pem)
        self.key.write_bytes(key_pem)
        self._tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self._tmp.name)
        self.httpd = None
        self.start_server(cert=str(self.cert), key=str(self.key))
        self.users.add_user("alice", PASSWORD)

    def test_server_and_client_work_with_the_generated_certificate(self):
        backend = RemoteBackend(self.url, ca_file=str(self.cert))
        backend.login("alice", PASSWORD)
        backend.add_task(Task(title="via make_cert"))
        self.assertEqual(backend.list_tasks()[0].title, "via make_cert")

    def test_certificate_lists_the_requested_addresses(self):
        text = self.cert.read_text()
        self.assertIn("BEGIN CERTIFICATE", text)
        from cryptography import x509
        cert = x509.load_pem_x509_certificate(self.cert.read_bytes())
        san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        names = {str(v) for v in san.get_values_for_type(x509.DNSName)}
        ips = {str(v) for v in san.get_values_for_type(x509.IPAddress)}
        self.assertEqual(names, {"myserver.local", "localhost"})
        self.assertEqual(ips, {"192.168.1.50", "127.0.0.1"})

    def test_untrusted_without_the_certificate_file(self):
        with self.assertRaises(NetworkError):
            RemoteBackend(self.url).login("alice", PASSWORD)


class ClientInputTests(unittest.TestCase):
    def test_only_http_and_https_addresses_are_accepted(self):
        for bad in ("file:///etc/passwd", "ftp://example.com", "example.com", ""):
            with self.assertRaises(BackendError):
                RemoteBackend(bad)


if __name__ == "__main__":
    unittest.main()
