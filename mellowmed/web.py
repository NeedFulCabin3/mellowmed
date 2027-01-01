"""Local browser screens. They send the same commands as `play`, so the access rules match."""
import json
import secrets
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from .session import ACCESS

PAGE = Path(__file__).with_name("index.html")


class App:
    def __init__(self, auth, session):
        self.auth, self.session, self.tokens = auth, session, {}

    def handle(self, msg, token):
        op, s = msg.get("op"), self.session
        if op == "state":
            return {"ready": self.auth.ready()}
        if op == "setup":
            if self.auth.ready():
                raise ValueError("passwords are already set")
            self.auth.set_passwords(msg["passwords"])
            return {"ready": True}
        if op == "login":
            role = self.auth.login(msg["password"])
            if not role:
                raise ValueError("wrong password")
            token = secrets.token_urlsafe(24)
            self.tokens[token] = role
            return {"token": token, **self.view(role, "status")}
        if op == "logout":
            self.tokens.pop(token, None)
            return {}
        if token not in self.tokens:
            raise PermissionError("please sign in")
        role = self.tokens[token]
        s.tick()
        if op == "map":
            if role not in ACCESS["beds"]:
                raise PermissionError("no access to the map")
            return {"rooms": s.map(role)}
        line = msg.get("line", "")
        if op == "poll" and line.split(" ")[0] not in ("", "status", "beds", "stock", "salaries"):
            raise ValueError("that cannot be refreshed")
        return self.view(role, line)

    def view(self, role, line):
        s = self.session
        text = s.command(role, line)
        return {"role": role, "text": text, "alerts": s.alerts,
                "seconds": int(max(s.sim, s.k.now) * 60), "speed": s.speed, "paused": s.paused,
                "can": [n for n, roles in ACCESS.items() if role in roles],
                "dial": {d: v for d, v in s.org.dial.items() if role in ("boss", d)},
                "low": s.low_stock(role),
                "inbox": [[n, s.org.department(d[0]), f"{d[0].split('/')[-1]}: {d[1]}"]
                          for n, d in s.mine(role).items()],
                "score": s.score(role),
                "board": None if role != "boss" else {
                    "open": [[n, c["title"], c["ask"], c["cost"], c["report"]]
                             for n, c in s.board.open.items()],
                    "results": s.board.results}}


def make_server(app, port):
    class Handler(BaseHTTPRequestHandler):
        def reply(self, code, body, kind="application/json"):
            self.send_response(code)
            self.send_header("Content-Type", f"{kind}; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def local(self):  # blocks other host names pointed at this machine
            return self.headers.get("Host", "").split(":")[0] in ("127.0.0.1", "localhost")

        def do_GET(self):
            if self.path != "/" or not self.local():
                return self.reply(404, b"{}")
            self.reply(200, PAGE.read_bytes(), "text/html")

        def do_POST(self):
            try:
                if not self.local() or self.headers.get("Content-Type") != "application/json":
                    raise PermissionError("request refused")
                size = min(int(self.headers.get("Content-Length", 0)), 10000)
                out = app.handle(json.loads(self.rfile.read(size)), self.headers.get("X-Token"))
                self.reply(200, json.dumps(out).encode())
            except (ValueError, KeyError, PermissionError) as error:
                self.reply(400, json.dumps({"error": str(error)}).encode())

        def log_message(self, *args):
            pass

    return HTTPServer(("127.0.0.1", port), Handler)


def serve(auth, session, port=8000):
    session.org.freeze = False  # the live clock keeps going; decisions wait in the inbox
    session.tick()
    server = make_server(App(auth, session), port)
    url = f"http://127.0.0.1:{server.server_port}"
    print(f"MellowMed is at {url}  (Ctrl+C to stop)")
    webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print()
    finally:
        server.server_close()
