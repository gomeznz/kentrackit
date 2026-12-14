"""
Radio sign-out: a bank of radios shared by a crew (e.g. an airport fire service's 10 portables).

At the start of a shift people pick their name on the sign-out board and the radio they're
carrying. While they have it, the radio is called by their name with its number, "Alex (0001)",
everywhere: on the map, in alerts and emergency pushes, reports, the LCD. The unit ID itself
(U00001) never changes, so its history stays in one place. Returning it (or the end-of-shift return, if
set) gives the radio its own name back. Every sign-out is kept, so "who had 0003 at 2:14 am?"
has an answer.

The crew is its own list, managed by the company's administrators and dispatchers: the people
carrying radios don't need KenTrackIt logins. A station tablet can use a board link that opens
only the sign-out board.
"""
import secrets
import time

from .auth import _h

SCHEMA = """
CREATE TABLE IF NOT EXISTS crew (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    active INTEGER DEFAULT 1,
    created REAL
);
CREATE TABLE IF NOT EXISTS radio_signouts (
    id INTEGER PRIMARY KEY,
    unit_id TEXT NOT NULL,
    crew_id INTEGER,
    name TEXT NOT NULL,
    base_alias TEXT DEFAULT '',
    out_t REAL NOT NULL,
    in_t REAL,
    out_by TEXT,
    in_by TEXT
);
-- a radio an administrator has taken off the board for now (out of service, in repair...)
CREATE TABLE IF NOT EXISTS radio_status (
    unit_id TEXT PRIMARY KEY,
    tag TEXT NOT NULL,
    note TEXT DEFAULT '',
    t REAL,
    set_by TEXT
);
CREATE INDEX IF NOT EXISTS radio_signouts_open ON radio_signouts (unit_id, in_t);
CREATE INDEX IF NOT EXISTS radio_signouts_time ON radio_signouts (out_t);
"""


class RadioError(ValueError):
    pass


PHOTO_MAX = 64 * 1024       # the page sends about 15 KB


def photo_type(data):
    """The picture's content type from its first bytes, or None if it isn't one we show."""
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def display_name(person, unit_id):
    """What a signed-out radio is called: the person, with the radio's own number kept on it."""
    return f"{person} ({short_id(unit_id)})"


def short_id(unit_id):
    """U00001 -> 0001: what's printed on the radio."""
    digits = "".join(ch for ch in unit_id if ch.isdigit())
    return digits[-4:].rjust(4, "0") if digits else unit_id


class Radios:
    def __init__(self, app):
        self.app = app
        self.db, self.lock = app.store.db, app.store.lock
        with self.lock:
            self.db.executescript(SCHEMA)
            cols = {r[1] for r in self.db.execute("PRAGMA table_info(crew)")}
            if "photo" not in cols:
                self.db.execute("ALTER TABLE crew ADD COLUMN photo BLOB")
                self.db.execute("ALTER TABLE crew ADD COLUMN photo_t REAL")
                self.db.commit()

    @property
    def cfg(self):
        return self.app.cfg["radios"]

    def enabled(self):
        return bool(self.cfg["enabled"])

    # ---- the crew -------------------------------------------------------------------------
    def crew(self, include_inactive=False):
        # "photo" is when the photo was set (it goes in the picture's address, so a new one shows
        # straight away), or None: the board then shows the person's initials.
        q = ("SELECT id, name, active, photo_t AS photo FROM crew" + ("" if include_inactive else " WHERE active=1") +
             " ORDER BY name COLLATE NOCASE")
        with self.lock:
            return [dict(r) for r in self.db.execute(q)]

    def save_crew(self, data, crew_id=None):
        name = " ".join(str(data.get("name", "")).split())[:40]
        if not name:
            raise RadioError("Enter the person's name")
        with self.lock, self.db:
            other = self.db.execute("SELECT id FROM crew WHERE name=? COLLATE NOCASE AND active=1", (name,)).fetchone()
            if other and other[0] != crew_id:
                raise RadioError(f"{name} is already on the list")
            if crew_id is None:
                cid = self.db.execute("INSERT INTO crew (name, active, created) VALUES (?,1,?)", (name, time.time())).lastrowid
            else:
                cid = crew_id
                if not self.db.execute("SELECT 1 FROM crew WHERE id=?", (cid,)).fetchone():
                    raise RadioError("No such person")
                self.db.execute("UPDATE crew SET name=?, active=? WHERE id=?", (name, int(data.get("active", True)), cid))
        # a renamed person keeps their radio, under the new name
        held = self.holding(cid)
        if held and crew_id is not None:
            with self.lock, self.db:
                self.db.execute("UPDATE radio_signouts SET name=? WHERE id=?", (name, held["id"]))
            self._set_name(held["unit_id"], display_name(name, held["unit_id"]))
        return {"id": cid, "name": name}

    def remove_crew(self, crew_id, by):
        held = self.holding(crew_id)
        if held:
            self.sign_in(held["unit_id"], by)
        with self.lock, self.db:
            # kept for the history, just off the board; their photo isn't kept
            self.db.execute("UPDATE crew SET active=0, photo=NULL, photo_t=NULL WHERE id=?", (crew_id,))

    # ---- photos ---------------------------------------------------------------------------
    def set_photo(self, crew_id, data):
        """A small picture of the person for their card. The browser scales it down before
        sending; this only takes what's already small and really is a picture."""
        if not data:
            raise RadioError("No picture was sent")
        if len(data) > PHOTO_MAX:
            raise RadioError("That picture is too large")
        if not photo_type(data):
            raise RadioError("That isn't a JPEG, PNG or WebP picture")
        t = time.time()
        with self.lock, self.db:
            n = self.db.execute("UPDATE crew SET photo=?, photo_t=? WHERE id=? AND active=1", (data, t, crew_id)).rowcount
        if not n:
            raise RadioError("No such person")
        return t

    def clear_photo(self, crew_id):
        with self.lock, self.db:
            self.db.execute("UPDATE crew SET photo=NULL, photo_t=NULL WHERE id=?", (crew_id,))

    def photo(self, crew_id):
        """-> (bytes, content type) or None."""
        with self.lock:
            r = self.db.execute("SELECT photo FROM crew WHERE id=? AND active=1", (crew_id,)).fetchone()
        if not r or not r[0]:
            return None
        data = bytes(r[0])
        return data, photo_type(data)

    def crew_name(self, crew_id):
        with self.lock:
            r = self.db.execute("SELECT name FROM crew WHERE id=?", (crew_id,)).fetchone()
        return r[0] if r else str(crew_id)

    # ---- the bank of radios -------------------------------------------------------------------
    def bank(self):
        """The radios on the board: the chosen ones, or every radio (not phones) if none chosen."""
        chosen = self.cfg["units"]
        units = {u["id"]: u for u in self.app.store.units()}
        if chosen:
            ids = [u for u in chosen if u in units] + [u for u in chosen if u not in units]
        else:
            ids = sorted(u for u in units if not u.startswith("PH"))
        return ids, units

    def open_signouts(self):
        with self.lock:
            rows = self.db.execute("SELECT * FROM radio_signouts WHERE in_t IS NULL").fetchall()
        return {r["unit_id"]: dict(r) for r in rows}

    def holding(self, crew_id):
        with self.lock:
            r = self.db.execute("SELECT * FROM radio_signouts WHERE in_t IS NULL AND crew_id=?", (crew_id,)).fetchone()
        return dict(r) if r else None

    def statuses(self):
        with self.lock:
            return {r["unit_id"]: dict(r) for r in self.db.execute("SELECT * FROM radio_status")}

    def set_status(self, unit_id, tag, note, by):
        """Tag a radio as unavailable ("Out of service", with a note), or clear it with an empty
        tag. A tagged radio can't be signed out; one that's out is returned first."""
        ids, _ = self.bank()
        if unit_id not in ids:
            raise RadioError("That radio isn't on the board")
        tag = " ".join(str(tag or "").split())[:24]
        note = " ".join(str(note or "").split())[:80]
        if tag and unit_id in self.open_signouts():
            self.sign_in(unit_id, by, publish=False)
        with self.lock, self.db:
            if tag:
                self.db.execute("INSERT INTO radio_status (unit_id, tag, note, t, set_by) VALUES (?,?,?,?,?) "
                                "ON CONFLICT(unit_id) DO UPDATE SET tag=excluded.tag, note=excluded.note, "
                                "t=excluded.t, set_by=excluded.set_by", (unit_id, tag, note, self.app.now(), by))
            else:
                self.db.execute("DELETE FROM radio_status WHERE unit_id=?", (unit_id,))
        self.app.store.add_event("radios", f"{short_id(unit_id)} ({unit_id}) marked " +
                                 (f"{tag}" + (f": {note}" if note else "") if tag else "available") + f" [{by}]")
        self._publish()
        return {"unit": unit_id, "tag": tag, "note": note}

    def board(self):
        ids, units = self.bank()
        out = self.open_signouts()
        tagged = self.statuses()
        now = self.app.now()
        radios = []
        for uid in ids:
            u = units.get(uid) or {}
            s = out.get(uid)
            radios.append({
                "unit": uid, "short": short_id(uid),
                "name": (s["base_alias"] if s else u.get("alias")) or "",
                "holder": {"crew_id": s["crew_id"], "name": s["name"], "since": s["out_t"]} if s else None,
                "status": ({"tag": tagged[uid]["tag"], "note": tagged[uid]["note"], "since": tagged[uid]["t"]}
                           if uid in tagged else None),
                "last_seen": u.get("last_seen"), "power": u.get("power") or "",
            })
        return {"enabled": self.enabled(), "radios": radios, "crew": self.crew(), "now": now,
                "labels": self.cfg["labels"], "tags": self.cfg["tags"],
                "auto_return_h": self.cfg["auto_return_h"], "title": self.app.cfg["web"]["title"]}

    # ---- signing out and in ----------------------------------------------------------------------
    def _set_name(self, unit_id, name):
        u = self.app.store.set_unit(unit_id, alias=name)
        self.app.broker.publish("unit", u)

    def _publish(self):
        self.app.broker.publish("radios", {"t": time.time()})

    def sign_out(self, unit_id, crew_id, by):
        """crew_id takes unit_id. Hands over from whoever had it, and returns the person's
        previous radio: one radio each."""
        if not self.enabled():
            raise RadioError("Radio sign-out isn't turned on")
        ids, units = self.bank()
        if unit_id not in ids:
            raise RadioError("That radio isn't on the board")
        st = self.statuses().get(unit_id)
        if st:
            raise RadioError(f"{short_id(unit_id)} can't be taken: {st['tag']}" + (f" ({st['note']})" if st["note"] else ""))
        with self.lock:
            c = self.db.execute("SELECT id, name FROM crew WHERE id=? AND active=1", (crew_id,)).fetchone()
        if not c:
            raise RadioError("Pick your name from the list")
        notes = []
        mine = self.holding(crew_id)
        if mine and mine["unit_id"] == unit_id:
            return {"unit": unit_id, "name": c["name"], "notes": ["You already have this radio"]}
        if mine:
            self.sign_in(mine["unit_id"], by, publish=False)
            notes.append(f"{short_id(mine['unit_id'])} returned")
        cur = self.open_signouts().get(unit_id)
        if cur:
            self.sign_in(unit_id, by, publish=False, handed_to=c["name"])
            notes.append(f"taken over from {cur['name']}")
        # read now: a hand-over above has just given the radio its own name back
        base = (self.app.store.unit(unit_id) or {}).get("alias") or ""
        now = self.app.now()
        with self.lock, self.db:
            self.db.execute("INSERT INTO radio_signouts (unit_id, crew_id, name, base_alias, out_t, out_by) VALUES (?,?,?,?,?,?)",
                            (unit_id, c["id"], c["name"], base, now, by))
        self._set_name(unit_id, display_name(c["name"], unit_id))
        self.app.store.add_event("radios", f"{c['name']} signed out {short_id(unit_id)} ({unit_id})" +
                                 (f": {', '.join(notes)}" if notes else "") + f" [{by}]")
        self._publish()
        return {"unit": unit_id, "name": c["name"], "notes": notes}

    def sign_in(self, unit_id, by, publish=True, handed_to=None):
        s = self.open_signouts().get(unit_id)
        if not s:
            raise RadioError("That radio isn't signed out")
        now = self.app.now()
        with self.lock, self.db:
            self.db.execute("UPDATE radio_signouts SET in_t=?, in_by=? WHERE id=?",
                            (now, f"handed to {handed_to}" if handed_to else by, s["id"]))
        self._set_name(unit_id, s["base_alias"] or "")
        if not handed_to:
            self.app.store.add_event("radios", f"{s['name']} returned {short_id(unit_id)} ({unit_id}) [{by}]")
        if publish:
            self._publish()
        return {"unit": unit_id, "name": s["name"]}

    def renamed(self, unit_id, alias):
        """An administrator renamed a radio: while it's signed out, that's its own name for
        when it comes back. -> the name the unit should show now."""
        s = self.open_signouts().get(unit_id)
        if not s:
            return alias
        shown = display_name(s["name"], unit_id)
        # Saved with the holder's name still in the box (say, only the colour was changed): that
        # isn't a new name for the radio, so its own name stays as it was.
        if (alias or "").strip() != shown:
            with self.lock, self.db:
                self.db.execute("UPDATE radio_signouts SET base_alias=? WHERE id=?", ((alias or "").strip(), s["id"]))
        return shown

    def own_names(self):
        """{unit: {"own_name", "signed_out_to"}} for radios that are out, so Settings can show
        and edit the radio's own name instead of its holder's."""
        return {uid: {"own_name": s["base_alias"] or "", "signed_out_to": s["name"]}
                for uid, s in self.open_signouts().items()}

    def tick(self):
        """End-of-shift return, from housekeeping."""
        hours = self.cfg["auto_return_h"]
        if not self.enabled() or not hours:
            return
        cutoff = self.app.now() - hours * 3600
        for uid, s in self.open_signouts().items():
            if s["out_t"] < cutoff:
                self.sign_in(uid, f"automatically after {hours:g} h")

    def history(self, t0, t1):
        with self.lock:
            rows = self.db.execute("SELECT unit_id, name, out_t, in_t, out_by, in_by FROM radio_signouts "
                                   "WHERE out_t < ? AND (in_t IS NULL OR in_t >= ?) ORDER BY out_t DESC LIMIT 5000",
                                   (t1, t0)).fetchall()
        return [dict(r, short=short_id(r["unit_id"])) for r in rows]

    # ---- the station tablet's link ---------------------------------------------------------------------
    def new_board_key(self):
        key = self.app.session_prefix + "rb_" + secrets.token_urlsafe(24)
        self.app.update_settings({"radios": {"board_key_hash": _h(key)}})
        return key

    def revoke_board_key(self):
        self.app.update_settings({"radios": {"board_key_hash": ""}})

    def board_key_ok(self, key):
        h = self.cfg.get("board_key_hash") or ""
        return bool(key and h and self.enabled() and secrets.compare_digest(h, _h(key)))
