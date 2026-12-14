"""The log shown under Settings > Logging: everything KenTrackIt records about itself and what
people did, sorted into a few categories so it can be filtered.

Entries are the rows of the events table. They were never given a category when written (most
are older than this page), so each is sorted here from its kind and its wording."""
import re

CATEGORIES = [
    ("logins", "Sign-ins"),
    ("users", "Users"),
    ("settings", "Settings"),
    ("alerts", "Alerts"),
    ("radios", "Radios"),
    ("voice", "Voice"),
    ("system", "System"),
]
IDS = [c for c, _ in CATEGORIES]

# audit lines read "<who>: <what they did>"; the first rule that matches the "what" decides
_AUDIT = [
    ("logins", re.compile(r"signed in|signed out|sign-in as|sign-in refused|two-factor code|support session")),
    ("users", re.compile(r"\buser \b|password|two-factor|administrator|account created|support account")),
    ("alerts", re.compile(r"acknowledged|test emergency")),
    ("voice", re.compile(r"recording of|talked to")),
    ("radios", re.compile(r"\bunit \b|\bzone \b|sign-out list|photo|polled ")),
    ("system", re.compile(r"restarted|database backup|serial capture|phone app|tile cache|imported|company created")),
]
_KIND = {
    "settings": "settings",
    "alert": "alerts",
    "radios": "radios", "status": "radios", "display": "radios", "phone": "radios",
    "dispatch": "voice",
}


def category(kind, detail):
    """Which category an event belongs to."""
    if kind == "audit":
        what = (detail or "").split(": ", 1)[-1].lower()
        for cat, rx in _AUDIT:
            if rx.search(what):
                return cat
        return "settings"        # what's left is people changing how the system is set up
    if kind == "poll":
        return "radios" if "didn't answer" in (detail or "") else "system"
    # the radio link, the gateway, the clock, recording faults and anything new
    return _KIND.get(kind, "system")


def page(store, cats=None, q="", before=None, limit=100, scan=20000):
    """Newest first. -> (rows, more): rows of {id, t, kind, cat, unit, text}; more says whether
    older matching entries may exist."""
    want = (set(cats or ()) & set(IDS)) or set(IDS)      # no kinds named (or none we know): everything
    q = (q or "").strip().lower()
    out, seen = [], 0
    while len(out) < limit and seen < scan:
        rows = store.events_page(500, before)
        if not rows:
            return out, False
        for r in rows:
            before = r["id"]
            seen += 1
            cat = category(r["kind"], r["detail"])
            if cat not in want:
                continue
            if q and q not in (r["detail"] or "").lower() and q not in (r["unit_id"] or "").lower():
                continue
            out.append({"id": r["id"], "t": r["rx_time"], "kind": r["kind"], "cat": cat,
                        "unit": r["unit_id"], "text": r["detail"] or ""})
            if len(out) >= limit:
                break
    return out, True
