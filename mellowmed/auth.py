"""One password per role. Only salted scrypt hashes are stored, with a login audit log."""
import hashlib
import hmac
import json
import secrets
import time
from pathlib import Path

ROLES = ["boss", "finance", "hr", "clinical", "operations", "stores", "pharmacy"]


def _hash(password, salt):
    return hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2 ** 14, r=8, p=1).hex()


class Auth:
    def __init__(self, path="mellowmed_users.json", clock=time.time):
        self.path, self.clock = Path(path), clock
        self.data = (json.loads(self.path.read_text()) if self.path.exists()
                     else {"users": {}, "failures": 0, "locked_until": 0, "log": []})

    def ready(self):
        return all(role in self.data["users"] for role in ROLES)

    def _save(self):
        self.path.write_text(json.dumps(self.data, indent=1))

    def set_passwords(self, passwords):
        if sorted(passwords) != sorted(ROLES):
            raise ValueError("every role needs a password")
        if len(set(passwords.values())) != len(ROLES):
            raise ValueError("two roles cannot share a password")
        if min(map(len, passwords.values())) < 6:
            raise ValueError("passwords need at least 6 characters")
        for role, password in passwords.items():
            salt = secrets.token_hex(16)
            self.data["users"][role] = {"salt": salt, "hash": _hash(password, salt)}
        self.data.update(failures=0, locked_until=0)
        self._save()

    def login(self, password):
        """Returns the role this password opens, or None. Three misses lock for 60 seconds."""
        now = self.clock()
        if now < self.data["locked_until"]:
            raise PermissionError(f"locked, try again in {int(self.data['locked_until'] - now) + 1}s")
        role = next((r for r, u in self.data["users"].items()
                     if hmac.compare_digest(_hash(password, u["salt"]), u["hash"])), None)
        self.data["failures"] = 0 if role else self.data["failures"] + 1
        if self.data["failures"] >= 3:
            self.data.update(failures=0, locked_until=now + 60)
        self.data["log"] = (self.data["log"] + [[round(now), role or "FAILED"]])[-200:]
        self._save()
        return role
