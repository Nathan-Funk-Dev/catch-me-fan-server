"""
Player keys and access codes.

Keys (always on unless --codes): the patched game makes a random key on first run. The
first login for a Steam ID ties that key to it, and later logins must send the same key.
A player on a new PC, or with a wiped registry, has a new key:

    python accounts.py reset STEAMID          # let the next login set a new key

Codes (only with catchme_server.py --codes):

A code works like a password. The first time someone logs in with a fresh code,
it is tied to their Steam account. After that, only that Steam account can log
in with it, so a shared code is useless to anyone else.

    python accounts.py new                    # make one code
    python accounts.py new -n 5 --note kofi   # make five, with a note (e.g. buyer name)
    python accounts.py list
    python accounts.py revoke CODE            # stop a code from working
    python accounts.py unrevoke CODE
    python accounts.py unbind CODE            # let a code move to a different Steam account

The server re-reads data/accounts.json on every login, so this tool can be used
while the server is running.
"""
import argparse
import hashlib
import hmac
import json
import os
import secrets
import time

ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"   # no 0/O, 1/I
CODE_LEN = 10
DEFAULT_DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")


class Accounts:
    def __init__(self, data_dir: str):
        self.path = os.path.join(data_dir, "accounts.json")
        os.makedirs(data_dir, exist_ok=True)

    def load(self) -> dict:
        if not os.path.exists(self.path):
            return {}
        with open(self.path, encoding="utf-8") as fh:
            return json.load(fh).get("codes", {})

    def save(self, codes: dict):
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump({"codes": codes}, fh, indent=1)
        os.replace(tmp, self.path)

    def new(self, note: str = "") -> str:
        codes = self.load()
        while True:
            code = "".join(secrets.choice(ALPHABET) for _ in range(CODE_LEN))
            if code not in codes:
                break
        codes[code] = {"steam_id": None, "note": note, "created": time.time(),
                       "redeemed": None, "revoked": False}
        self.save(codes)
        return code

    def check(self, code: str, steam_id: str):
        """-> (ok, message for the player). Binds a fresh code to steam_id."""
        code = normalize(code)
        if not code:
            return False, "Enter your access code"
        codes = self.load()
        entry = codes.get(code)
        if entry is None:
            return False, "That access code is not valid"
        if entry.get("revoked"):
            return False, "That access code has been disabled"
        if entry.get("steam_id") is None:
            entry["steam_id"] = steam_id
            entry["redeemed"] = time.time()
            self.save(codes)
            return True, "redeemed"
        if entry["steam_id"] != steam_id:
            return False, "That access code belongs to another Steam account"
        return True, "ok"

    def find(self, code: str):
        codes = self.load()
        return codes, codes.get(normalize(code))


class PlayerKeys:
    """Steam ID -> hash of the key its first login sent."""

    def __init__(self, data_dir: str):
        self.path = os.path.join(data_dir, "keys.json")
        os.makedirs(data_dir, exist_ok=True)

    def load(self) -> dict:
        if not os.path.exists(self.path):
            return {}
        with open(self.path, encoding="utf-8") as fh:
            return json.load(fh)

    def save(self, keys: dict):
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(keys, fh, indent=1)
        os.replace(tmp, self.path)

    def check(self, steam_id: str, key: str) -> bool:
        digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
        keys = self.load()
        if steam_id not in keys:
            keys[steam_id] = digest
            self.save(keys)
            return True
        return hmac.compare_digest(keys[steam_id], digest)

    def reset(self, steam_id: str) -> bool:
        keys = self.load()
        if keys.pop(steam_id, None) is None:
            return False
        self.save(keys)
        return True


def normalize(code: str) -> str:
    return "".join(c for c in (code or "").upper() if c.isalnum())


def main():
    ap = argparse.ArgumentParser(description="Manage player keys and access codes")
    ap.add_argument("--data", default=DEFAULT_DATA)
    sub = ap.add_subparsers(dest="cmd", required=True)
    n = sub.add_parser("new")
    n.add_argument("-n", type=int, default=1)
    n.add_argument("--note", default="")
    sub.add_parser("list")
    for c in ("revoke", "unrevoke", "unbind"):
        sub.add_parser(c).add_argument("code")
    sub.add_parser("reset", help="forget a player's key").add_argument("steam_id")
    args = ap.parse_args()
    if args.cmd == "reset":
        print("reset done" if PlayerKeys(args.data).reset(args.steam_id) else "no key for that Steam ID")
        return
    acc = Accounts(args.data)

    if args.cmd == "new":
        for _ in range(args.n):
            print(acc.new(args.note))
    elif args.cmd == "list":
        codes = acc.load()
        print("%-12s %-18s %-8s %s" % ("CODE", "STEAM ID", "STATUS", "NOTE"))
        for code, e in sorted(codes.items(), key=lambda kv: kv[1]["created"]):
            status = "revoked" if e.get("revoked") else ("used" if e.get("steam_id") else "unused")
            print("%-12s %-18s %-8s %s" % (code, e.get("steam_id") or "-", status, e.get("note", "")))
        print("%d code(s)" % len(codes))
    else:
        codes, e = acc.find(args.code)
        if e is None:
            raise SystemExit("no such code")
        if args.cmd == "revoke":
            e["revoked"] = True
        elif args.cmd == "unrevoke":
            e["revoked"] = False
        else:
            e["steam_id"] = None
            e["redeemed"] = None
        acc.save(codes)
        print(args.cmd, "done")


if __name__ == "__main__":
    main()
