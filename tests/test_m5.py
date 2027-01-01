import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from mellowmed.auth import ROLES, Auth
from mellowmed.session import Session
from mellowmed.web import App, make_server


class M5Web(unittest.TestCase):
    def test_browser_flow(self):
        with tempfile.TemporaryDirectory() as folder:
            server = make_server(App(Auth(Path(folder) / "u.json"), Session()), 0)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            url = f"http://127.0.0.1:{server.server_port}"

            def call(msg, token=""):
                request = urllib.request.Request(url + "/api", json.dumps(msg).encode(),
                                                 {"Content-Type": "application/json", "X-Token": token})
                try:
                    return json.load(urllib.request.urlopen(request))
                except urllib.error.HTTPError as error:
                    return json.load(error)

            try:
                self.assertIn(b"MellowMed", urllib.request.urlopen(url).read())
                passwords = {r: f"{r}-secret" for r in ROLES}
                self.assertTrue(call({"op": "setup", "passwords": passwords})["ready"])
                self.assertIn("error", call({"op": "setup", "passwords": passwords}))
                self.assertIn("error", call({"op": "cmd", "line": "status"}, "guess"))
                token = call({"op": "login", "password": "hr-secret"})["token"]
                reply = call({"op": "cmd", "line": "save x.db"}, token)
                self.assertIn("Access denied", reply["text"])
                self.assertEqual(list(reply["dial"]), ["hr"])
            finally:
                server.shutdown()
                server.server_close()
