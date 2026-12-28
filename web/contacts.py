"""Shared contacts file on the server: callsign, name, notes. Saved only when the user presses save (no automatic adding)."""
import json, os, tempfile
from compose import valid_call

MAX_NAME, MAX_NOTES = 40, 200


class Contacts:
    def __init__(self, path):
        self.path = path
        self.data = {}
        if os.path.exists(path):
            with open(path) as f:
                self.data = {k: v for k, v in json.load(f).items() if valid_call(k)}

    def listing(self):
        return [{"call": c, "name": v.get("name", ""), "notes": v.get("notes", "")} for c, v in sorted(self.data.items())]

    def save(self, call, name="", notes=""):
        call = call.strip().upper()
        if not valid_call(call):
            raise ValueError("%r is not a valid callsign" % call)
        if len(name) > MAX_NAME or len(notes) > MAX_NOTES:
            raise ValueError("name is limited to %d and notes to %d characters" % (MAX_NAME, MAX_NOTES))
        self.data[call] = {"name": name, "notes": notes}
        self._write()

    def delete(self, call):
        if self.data.pop(call.strip().upper(), None) is not None:
            self._write()

    def _write(self):
        d = os.path.dirname(self.path) or "."
        fd, tmp = tempfile.mkstemp(dir=d, prefix=".contacts-")
        with os.fdopen(fd, "w") as f:
            json.dump(self.data, f, indent=1, sort_keys=True)
        os.replace(tmp, self.path)
