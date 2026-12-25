"""Testhilfe: ein echter FTP-Server mit schaltbaren Störungen."""

from __future__ import annotations

from pathlib import Path
import threading

from pyftpdlib.authorizers import DummyAuthorizer
from pyftpdlib.handlers import FTPHandler
from pyftpdlib.ioloop import IOLoop
from pyftpdlib.servers import FTPServer


class Server:
    """FTP-Server mit schaltbaren Störungen."""

    def __init__(self, root, handler=FTPHandler, **settings):
        self.root = Path(root)
        (self.root / "qr").mkdir()
        self.authorizer = DummyAuthorizer()
        self.authorizer.add_user("u", "p", str(root), perm="elradfmwMT")
        self.logins = 0
        outer = self

        class Handler(handler):
            authorizer = outer.authorizer
            # Die Uhr steht in den Tests, eine Wartezeit liefe nie ab.
            auth_failed_timeout = 0

            def on_login(self, username):
                outer.logins += 1

        for key, value in settings.items():
            setattr(Handler, key, value)
        self.handler = Handler
        self.server = None
        self.port = 0
        self.start()

    def start(self):
        self.server = FTPServer(("127.0.0.1", self.port), self.handler, ioloop=IOLoop())
        self.port = self.server.address[1]
        self._run = threading.Event()
        self._run.set()

        def loop():
            while self._run.is_set():
                self.server.serve_forever(timeout=0.02, blocking=False)
            self.server.close_all()

        self._thread = threading.Thread(target=loop, daemon=True)
        self._thread.start()

    def stop(self):
        self._run.clear()
        self._thread.join()

    def writable(self, allowed):
        self.authorizer.user_table["u"]["perm"] = "elradfmwMT" if allowed else "elr"

    @property
    def files(self):
        return {
            path.name: path.read_bytes()
            for path in sorted((self.root / "qr").iterdir())
        }
