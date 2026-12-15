"""
User accounts, sessions, roles and unit restrictions.

Roles
  admin       everything: settings, users, backups, plus all dispatcher rights
  dispatcher  map, acknowledge alerts, edit zones, name units, reports, exports
  viewer      map and reports, read-only (also good for a wall-display account)

Any user can be restricted to a list of units; they then only see those units' positions,
history, alerts, reports and exports. Alerts not tied to a unit (e.g. an emergency whose unit
couldn't be identified) are shown to everyone.
"""
import base64
import hashlib
import json
import re
import secrets
import threading
import time

from . import config as config_mod
from . import twofactor

# Emergencies: everyone who can see one can acknowledge it ("ack_emergency"), which stops the alarm
# everywhere and puts their name on it. Only dispatchers and administrators can silence the alarm
# on their own screen or phone without acknowledging ("silence"): a viewer must not be able to
# make an alarm go quiet with nothing recorded. "ack" is every other kind of alert.
ROLES = {
    "admin": {"label": "Administrator",
              "perms": ["view", "reports", "export", "ack", "ack_emergency", "silence", "zones", "units", "poll", "listen",
                        "talk", "settings", "users", "backup", "radios"]},
    "dispatcher": {"label": "Dispatcher", "perms": ["view", "reports", "export", "ack", "ack_emergency", "silence", "zones",
                                                    "units", "poll", "listen", "talk", "radios"]},
    "viewer": {"label": "Viewer", "perms": ["view", "reports", "radios", "ack_emergency"]},
}

SESSION_IDLE_S = 12 * 3600          # normal login: signed out after 12 h without use
REMEMBER_S = 30 * 86400             # "keep me signed in": 30 days
MAX_FAILS, MAX_FAILS_IP, FAIL_WINDOW_S, LOCK_S = 5, 20, 300, 300   # per username / per address
USERNAME_RE = re.compile(r"^[A-Za-z0-9._-]{2,32}$")
SUPPORT_USER = "asi-support"        # hosted service: the account ASI's support sessions use

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
    display_name TEXT DEFAULT '',
    role TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    units TEXT,                     -- JSON list of unit IDs, NULL = all units
    enabled INTEGER DEFAULT 1,
    created REAL,
    last_login REAL
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL,
    created REAL, last_seen REAL, expires REAL,
    remember INTEGER, ip TEXT, agent TEXT
);
CREATE INDEX IF NOT EXISTS ix_sess_user ON sessions(user_id);
"""


class AuthError(Exception):
    pass


class TwoFactorNeeded(AuthError):
    """The password was right; the sign-in page should now ask for the authenticator code."""


def _h(token):
    return hashlib.sha256(token.encode()).hexdigest()


class Auth:
    def __init__(self, app):
        self.app = app
        self.db, self.lock = app.store.db, app.store.lock
        with self.lock:
            self.db.executescript(SCHEMA)
        self.fails = {}                 # key -> [timestamps]
        self.locked = {}                # key -> until
        self.basic_cache = {}           # Authorization header -> user id
        self.flock = threading.Lock()
        with self.lock, self.db:
            cols = {r[1] for r in self.db.execute("PRAGMA table_info(users)")}
            if "whats_new_seen" not in cols:     # v0.7
                self.db.execute("ALTER TABLE users ADD COLUMN whats_new_seen TEXT DEFAULT ''")
            if "totp_on" not in cols:            # v0.14: two-factor sign-in
                self.db.execute("ALTER TABLE users ADD COLUMN totp_secret TEXT DEFAULT ''")
                self.db.execute("ALTER TABLE users ADD COLUMN totp_on INTEGER DEFAULT 0")
                self.db.execute("ALTER TABLE users ADD COLUMN totp_last INTEGER DEFAULT 0")
                self.db.execute("ALTER TABLE users ADD COLUMN backup_codes TEXT DEFAULT '[]'")
        self._migrate_legacy()

    # ---- users ------------------------------------------------------------
    def _row(self, r):
        if not r:
            return None
        u = dict(r)
        u["units"] = json.loads(u["units"]) if u["units"] else None
        u["enabled"] = bool(u["enabled"])
        u["perms"] = ROLES.get(u["role"], ROLES["viewer"])["perms"]
        u["role_label"] = ROLES.get(u["role"], ROLES["viewer"])["label"]
        return u

    def public(self, u):
        out = {k: u[k] for k in ("id", "username", "display_name", "role", "role_label", "units",
                                 "enabled", "created", "last_login", "perms")}
        out["two_factor"] = bool(u.get("totp_on"))
        out["must_set_up_2fa"] = self.must_set_up(u)
        return out

    # ---- two-factor sign-in --------------------------------------------------
    def policy(self):
        return (self.app.cfg.get("security") or {}).get("two_factor", "optional")

    def must_set_up(self, u):
        """The company requires two-factor for this user and they haven't set it up yet."""
        if u.get("totp_on") or not u.get("id") or u["username"].lower() == SUPPORT_USER:
            return False
        p = self.policy()
        return p == "all" or (p == "admins" and u["role"] == "admin")

    def _issuer(self):
        title = (self.app.cfg.get("web") or {}).get("title") or "KenTrackIt"
        return title if "KenTrackIt" in title else f"KenTrackIt {title}"

    def twofa_start(self, user, password):
        if not config_mod.check_password(str(password), user["password_hash"]):
            raise AuthError("That's not your password")
        if user["totp_on"]:
            raise AuthError("Two-factor sign-in is already on")
        secret = twofactor.new_secret()
        with self.lock, self.db:
            self.db.execute("UPDATE users SET totp_secret=?, totp_on=0 WHERE id=?", (secret, user["id"]))
        return {"secret": secret, "uri": twofactor.uri(secret, user["username"], self._issuer())}

    def twofa_confirm(self, user, code):
        u = self.user(user["id"])
        if u["totp_on"] or not u["totp_secret"]:
            raise AuthError("Start the setup again")
        k = twofactor.matching_counter(u["totp_secret"], code)
        if k is None:
            raise AuthError("That code isn't right. Check the time on your phone and try the next code.")
        shown, hashes = twofactor.new_backup_codes()
        with self.lock, self.db:
            self.db.execute("UPDATE users SET totp_on=1, totp_last=?, backup_codes=? WHERE id=?",
                            (k, json.dumps(hashes), u["id"]))
        self.audit(u, "turned on two-factor sign-in")
        return shown

    def twofa_off(self, user, password):
        if not config_mod.check_password(str(password), user["password_hash"]):
            raise AuthError("That's not your password")
        self.twofa_reset(user["id"])
        self.audit(user, "turned off two-factor sign-in")

    def twofa_new_backup_codes(self, user, password):
        if not config_mod.check_password(str(password), user["password_hash"]):
            raise AuthError("That's not your password")
        if not user["totp_on"]:
            raise AuthError("Two-factor sign-in isn't on")
        shown, hashes = twofactor.new_backup_codes()
        with self.lock, self.db:
            self.db.execute("UPDATE users SET backup_codes=? WHERE id=?", (json.dumps(hashes), user["id"]))
        self.audit(user, "made new two-factor backup codes")
        return shown

    def twofa_reset(self, uid):
        """Clear a user's two-factor (their own choice, or an administrator's for a lost phone)."""
        with self.lock, self.db:
            self.db.execute("UPDATE users SET totp_on=0, totp_secret='', totp_last=0, backup_codes='[]' WHERE id=?", (uid,))
        self.basic_cache.clear()

    def twofa_status(self, user):
        return {"on": bool(user["totp_on"]), "backup_left": len(json.loads(user["backup_codes"] or "[]")),
                "policy": self.policy(), "must": self.must_set_up(user)}

    def _check_code(self, u, code):
        """True if code is this user's current authenticator code or an unused backup code."""
        k = twofactor.matching_counter(u["totp_secret"], code, after=u["totp_last"] or 0)
        if k is not None:
            with self.lock, self.db:
                self.db.execute("UPDATE users SET totp_last=? WHERE id=?", (k, u["id"]))
            return True
        left = twofactor.use_backup_code(u["backup_codes"], code)
        if left is not None:
            with self.lock, self.db:
                self.db.execute("UPDATE users SET backup_codes=? WHERE id=?", (left, u["id"]))
            self.audit(u, f"signed in with a backup code ({len(json.loads(left))} left)")
            return True
        return False

    def set_whats_new_seen(self, uid, version):
        with self.lock, self.db:
            self.db.execute("UPDATE users SET whats_new_seen=? WHERE id=?", (str(version)[:20], uid))

    def user(self, uid):
        with self.lock:
            return self._row(self.db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone())

    def by_name(self, username):
        with self.lock:
            return self._row(self.db.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone())

    def users(self):
        with self.lock:
            rows = self.db.execute("SELECT * FROM users ORDER BY username COLLATE NOCASE").fetchall()
        return [self._row(r) for r in rows]

    def needs_setup(self):
        with self.lock:
            return self.db.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0

    def _admins_left(self, excluding=None):
        with self.lock:
            return self.db.execute("SELECT COUNT(*) FROM users WHERE role='admin' AND enabled=1 AND id!=?",
                                   (excluding or -1,)).fetchone()[0]

    def save_user(self, data, uid=None, actor=None):
        """Create (uid None) or update a user from a dict of fields. Returns the user."""
        cur = self.user(uid) if uid else None
        if uid and not cur:
            raise AuthError("No such user")
        username = str(data.get("username", cur["username"] if cur else "")).strip()
        if not USERNAME_RE.match(username):
            raise AuthError("Username: 2-32 letters, numbers, . _ -")
        other = self.by_name(username)
        if other and (not cur or other["id"] != cur["id"]):
            raise AuthError(f"There's already a user called {username}")
        hub = getattr(self.app, "hub", None)
        if hub and (not cur or cur["username"].lower() != username.lower()):
            # on the hosted service people sign in without saying which company they're with,
            # so a username can only be used once across all companies
            if username.lower() == SUPPORT_USER and not data.get("_support"):
                raise AuthError(f"{username} is reserved for ASI support")
            if hub.username_taken(username, self.app):
                raise AuthError(f"The username {username} is already used on this service; pick another")
        role = data.get("role", cur["role"] if cur else "viewer")
        if role not in ROLES:
            raise AuthError("Unknown role")
        display = str(data.get("display_name", cur["display_name"] if cur else "")).strip()[:60]
        enabled = bool(data.get("enabled", cur["enabled"] if cur else True))
        units = data.get("units", cur["units"] if cur else None)
        if units is not None:
            if not isinstance(units, list) or not all(isinstance(x, str) and len(x) <= 32 for x in units):
                raise AuthError("Units must be a list of unit IDs")
            units = sorted(set(units))
        pw = data.get("password")
        if not cur and not pw:
            raise AuthError("Set a password for the new user")
        if pw is not None and pw != "":
            if len(str(pw)) < 8:
                raise AuthError("Password must be at least 8 characters")
            pw_hash = config_mod.hash_password(str(pw))
        else:
            pw_hash = cur["password_hash"] if cur else None

        if cur and cur["role"] == "admin" and cur["enabled"] and (role != "admin" or not enabled) \
                and self._admins_left(cur["id"]) == 0:
            raise AuthError("This is the last administrator; make someone else an administrator first")
        if cur and actor and actor["id"] == cur["id"] and (not enabled or role != cur["role"]):
            raise AuthError("You can't disable yourself or change your own role")

        units_json = json.dumps(units) if units is not None else None
        with self.lock, self.db:
            if cur:
                self.db.execute("UPDATE users SET username=?, display_name=?, role=?, password_hash=?, units=?, "
                                "enabled=? WHERE id=?", (username, display, role, pw_hash, units_json,
                                                          int(enabled), uid))
            else:
                uid = self.db.execute(
                    "INSERT INTO users (username, display_name, role, password_hash, units, enabled, created) "
                    "VALUES (?,?,?,?,?,?,?)", (username, display, role, pw_hash, units_json, int(enabled),
                                              time.time())).lastrowid
            if cur and (not enabled or (pw is not None and pw != "")):
                self.db.execute("DELETE FROM sessions WHERE user_id=?", (uid,))
        self.basic_cache.clear()
        return self.user(uid)

    def delete_user(self, uid, actor):
        u = self.user(uid)
        if not u:
            raise AuthError("No such user")
        if actor and actor["id"] == uid:
            raise AuthError("You can't delete your own account")
        if u["role"] == "admin" and u["enabled"] and self._admins_left(uid) == 0:
            raise AuthError("This is the last administrator")
        with self.lock, self.db:
            self.db.execute("DELETE FROM sessions WHERE user_id=?", (uid,))
            self.db.execute("DELETE FROM users WHERE id=?", (uid,))
        self.basic_cache.clear()
        return u

    def change_own_password(self, user, current, new, keep_token=None):
        if not config_mod.check_password(str(current), user["password_hash"]):
            raise AuthError("Current password is wrong")
        if len(str(new)) < 8:
            raise AuthError("New password must be at least 8 characters")
        with self.lock, self.db:
            self.db.execute("UPDATE users SET password_hash=? WHERE id=?",
                            (config_mod.hash_password(str(new)), user["id"]))
            # sign out everywhere else
            self.db.execute("DELETE FROM sessions WHERE user_id=? AND token_hash!=?",
                            (user["id"], _h(keep_token) if keep_token else ""))
        self.basic_cache.clear()

    def _migrate_legacy(self):
        """v0.2/v0.3 had one admin login in config.json; turn it into the first admin account."""
        web = self.app.cfg["web"]
        if self.needs_setup() and web.get("password_hash"):
            name = web.get("username") or "admin"
            if not USERNAME_RE.match(name):
                name = "admin"
            with self.lock, self.db:
                self.db.execute("INSERT INTO users (username, display_name, role, password_hash, enabled, created) "
                                "VALUES (?,?,?,?,1,?)", (name, "Administrator", "admin", web["password_hash"],
                                                         time.time()))
            self.app.store.add_event("audit", f"{name}: account created from the old single login")

    # ---- login / sessions -------------------------------------------------
    def _check_lock(self, *keys):
        now = time.time()
        with self.flock:
            for k in keys:
                if self.locked.get(k, 0) > now:
                    mins = int((self.locked[k] - now) // 60) + 1
                    raise AuthError(f"Too many failed attempts. Try again in {mins} min.")

    def _fail(self, *keys):
        now = time.time()
        with self.flock:
            for k in keys:
                lst = [t for t in self.fails.get(k, []) if now - t < FAIL_WINDOW_S] + [now]
                self.fails[k] = lst
                if len(lst) >= (MAX_FAILS_IP if k.startswith("ip:") else MAX_FAILS):
                    self.locked[k] = now + LOCK_S
                    self.fails[k] = []

    def login(self, username, password, remember, ip, agent, code=None):
        keys = (f"ip:{ip}", f"user:{str(username).lower()}")
        self._check_lock(*keys)
        u = self.by_name(str(username).strip())
        if not u or not config_mod.check_password(str(password), u["password_hash"]):
            self._fail(*keys)
            self.audit(None, f"failed sign-in as '{str(username)[:32]}' from {ip}")
            raise AuthError("Wrong username or password")
        if not u["enabled"]:
            self.audit(u, f"sign-in refused (account disabled) from {ip}")
            raise AuthError("This account is disabled")
        if getattr(self.app, "hub", None) and u["username"].lower() == SUPPORT_USER:
            self._fail(*keys)
            raise AuthError("Wrong username or password")
        if u["totp_on"]:
            if not code:
                raise TwoFactorNeeded("Enter the code from your authenticator app")
            if not self._check_code(u, code):
                self._fail(*keys)
                self.audit(u, f"wrong two-factor code from {ip}")
                raise TwoFactorNeeded("That code isn't right")
        token = self.create_session(u, remember, ip, agent)
        self.audit(u, f"signed in from {ip}")
        return token, u

    def create_session(self, u, remember, ip, agent, lifetime=None):
        """A new signed-in session for user u. On the hosted service the token starts with the
        company's prefix, which is how a request finds its company."""
        token = getattr(self.app, "session_prefix", "") + secrets.token_urlsafe(32)
        now = time.time()
        life = lifetime or (REMEMBER_S if remember else SESSION_IDLE_S)
        with self.lock, self.db:
            self.db.execute("INSERT INTO sessions VALUES (?,?,?,?,?,?,?,?)",
                            (_h(token), u["id"], now, now, now + life,
                             int(bool(remember or lifetime)), ip, str(agent)[:200]))
            self.db.execute("UPDATE users SET last_login=? WHERE id=?", (now, u["id"]))
            self.db.execute("DELETE FROM sessions WHERE expires < ?", (now,))
        return token

    def session_user(self, token):
        if not token:
            return None
        now = time.time()
        with self.lock:
            s = self.db.execute("SELECT * FROM sessions WHERE token_hash=?", (_h(token),)).fetchone()
        if not s or s["expires"] < now:
            return None
        u = self.user(s["user_id"])
        if not u or not u["enabled"]:
            return None
        if now - s["last_seen"] > 60:          # sliding expiry for normal sessions
            exp = s["expires"] if s["remember"] else now + SESSION_IDLE_S
            with self.lock, self.db:
                self.db.execute("UPDATE sessions SET last_seen=?, expires=? WHERE token_hash=?",
                                (now, exp, _h(token)))
        return u

    def logout(self, token):
        with self.lock, self.db:
            self.db.execute("DELETE FROM sessions WHERE token_hash=?", (_h(token),))

    def basic_user(self, header, ip):
        """HTTP Basic auth, for scripts and API access."""
        uid = self.basic_cache.get(header)
        if uid:
            u = self.user(uid)
            return u if u and u["enabled"] else None
        try:
            name, _, pw = base64.b64decode(header[6:]).decode().partition(":")
        except ValueError:
            return None
        try:
            self._check_lock(f"ip:{ip}", f"user:{name.lower()}")
        except AuthError:
            return None
        u = self.by_name(name)
        if not u or not u["enabled"] or not config_mod.check_password(pw, u["password_hash"]):
            self._fail(f"ip:{ip}", f"user:{name.lower()}")
            return None
        if u["totp_on"] or self.must_set_up(u):
            return None             # a password alone isn't enough for this account
        if len(self.basic_cache) > 100:
            self.basic_cache.clear()
        self.basic_cache[header] = u["id"]
        return u

    # ---- helpers ----------------------------------------------------------
    def audit(self, user, text):
        who = user["username"] if user else "-"
        self.app.store.add_event("audit", f"{who}: {text}", None, self.app.now())

    @staticmethod
    def can(user, perm):
        return bool(user) and perm in user["perms"]

    @staticmethod
    def sees(user, unit_id):
        """Can this user see this unit? Alerts with no unit (unit_id None) are visible to all."""
        return unit_id is None or user["units"] is None or unit_id in user["units"]


# ---- password reset from the command line (for whoever can log in to the server) -------------
def reset_password(db_path, username, password=None, out=print, service=None):
    """Set a new password for a user straight in the database, when nobody can sign in to do it.
    Also re-enables the account and signs it out everywhere. Returns 0 on success."""
    import getpass
    import os as _os
    from .store import Store

    if not _os.path.exists(db_path):
        out(f"No database at {db_path}")
        return 1

    class _Core:
        cfg = {"web": {"password_hash": ""}}

        def __init__(self):
            self.store = Store(db_path)

        @staticmethod
        def now():
            return time.time()

    auth = Auth(_Core())
    u = next((x for x in auth.users() if x["username"].lower() == str(username).lower()), None)
    if not u:
        names = ", ".join(x["username"] for x in auth.users()) or "(none)"
        out(f"No user called {username}. Users here: {names}")
        return 1
    if password is None:
        password = getpass.getpass(f"New password for {u['username']}: ")
        if getpass.getpass("Again: ") != password:
            out("The two passwords don't match; nothing changed.")
            return 1
    try:
        auth.save_user({"password": password, "enabled": True}, u["id"])
        had_2fa = bool(u["totp_on"])
        auth.twofa_reset(u["id"])
    except AuthError as e:
        out(str(e))
        return 1
    with auth.lock, auth.db:
        auth.db.execute("DELETE FROM sessions WHERE user_id=?", (u["id"],))
    auth.audit(u, "password reset from the server's command line")
    out(f"Done: {u['username']} has a new password and is signed out everywhere.")
    if had_2fa:
        out("Their two-factor sign-in was turned off too; they can set it up again in My account.")
    if service:
        out(f"If it says 'Too many failed attempts' when signing in, run: sudo systemctl restart {service}")
    return 0
