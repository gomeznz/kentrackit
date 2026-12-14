"""Settings > Logging: entries sorted into categories, filtered, paged and exported."""
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))

from radio_avl import config as config_mod, logs, web
from radio_avl.main import App
from test_hub import Client, free_port


def test_categories():
    c = logs.category
    assert c("audit", "alex: signed in from 10.0.0.5") == "logins"
    assert c("audit", "-: failed sign-in as 'root' from 10.0.0.9") == "logins"
    assert c("audit", "alex: wrong two-factor code from 10.0.0.5") == "logins"
    assert c("audit", "alex: support session opened by alex at ASI, from 10.0.0.5") == "logins"
    assert c("audit", "alex: updated user sam (role)") == "users"
    assert c("audit", "alex: reset two-factor sign-in for sam") == "users"
    assert c("audit", "sam: changed their password") == "users"
    assert c("audit", "alex: changed settings: alerts") == "settings"
    assert c("audit", "alex: made a new radio sign-out board link (the old one stops working)") == "settings"
    assert c("settings", "Settings changed: alerts") == "settings"
    assert c("audit", "sam: acknowledged 2 alerts") == "alerts"
    assert c("alert", "emergency: EMERGENCY from Truck 1 (status 224)") == "alerts"
    assert c("audit", "alex: updated unit U00001 (name 'Truck 1')") == "radios"
    assert c("audit", "alex: set a photo for Corey D on the radio sign-out list") == "radios"
    assert c("radios", "Nick P signed out 0001 (U00001)") == "radios"
    assert c("status", "status On scene") == "radios"
    assert c("audit", "sam: talked to everyone") == "voice"
    assert c("audit", "sam: played the recording of U00001 at 10:15") == "voice"
    assert c("audit", "alex: restarted the service") == "system"
    assert c("link", "serial open /dev/ttyUSB0 @ 9600") == "system"
    assert c("gateway", "gateway connected from 10.0.0.7") == "system"
    assert c("poll", "U00001 didn't answer a poll") == "radios"
    assert c("something-new", "whatever") == "system"
    assert set(logs.IDS) == {"logins", "users", "settings", "alerts", "radios", "voice", "system"}


def test_log_api(tmp_path):
    cfg = config_mod.merge(config_mod.DEFAULTS, {"data_dir": str(tmp_path), "web": {"host": "127.0.0.1", "port": free_port()}})
    app = App(cfg, str(tmp_path / "config.json"), "replay")
    app.auth.save_user({"username": "admin", "password": "password123", "role": "admin"})
    app.auth.save_user({"username": "disp", "password": "password123", "role": "dispatcher"})
    srv = web.serve(app)
    try:
        base = f"http://127.0.0.1:{cfg['web']['port']}"
        adm, disp, anon = Client(base), Client(base), Client(base)
        adm("POST", "/api/login", {"username": "admin", "password": "password123"})
        disp("POST", "/api/login", {"username": "disp", "password": "password123"})
        assert anon("GET", "/api/log")[0] == 401 and disp("GET", "/api/log")[0] == 403
        for i in range(130):
            app.store.add_event("link", f"serial error: test {i}")
        app.store.add_event("radios", "Nick P signed out 0001 (U00001)", "U00001")
        code, r = adm("GET", "/api/log")
        assert code == 200 and len(r["rows"]) == 100 and r["more"] is True
        assert [c["id"] for c in r["categories"]] == logs.IDS
        assert r["rows"][0]["cat"] == "radios" and r["rows"][0]["unit"] == "U00001"
        # older pages follow on from the last id, with no overlap
        r2 = adm("GET", f"/api/log?before={r['rows'][-1]['id']}")[1]
        assert r2["rows"] and r2["rows"][0]["id"] < r["rows"][-1]["id"]
        # one category, even when it is buried under another
        logins = adm("GET", "/api/log?cats=logins")[1]
        assert logins["rows"] and all(x["cat"] == "logins" for x in logins["rows"])
        assert any("admin: signed in" in x["text"] for x in logins["rows"])
        both = adm("GET", "/api/log?cats=logins,radios&limit=500")[1]["rows"]
        assert {x["cat"] for x in both} == {"logins", "radios"}
        # text search covers the entry and the unit
        assert [x["text"] for x in adm("GET", "/api/log?q=test%20129")[1]["rows"]] == ["serial error: test 129"]
        assert len(adm("GET", "/api/log?q=u00001")[1]["rows"]) == 1
        assert adm("GET", "/api/log?cats=nonsense")[1]["rows"]          # unknown kinds are ignored, not an empty log
        assert adm("GET", "/api/log?before=abc")[0] == 400
        # the export has the same filter and is itself logged
        code, csv_text = adm("GET", "/api/log.csv?cats=radios")
        lines = csv_text.decode().strip().splitlines()
        assert lines[0] == "time,category,unit_id,entry" and len(lines) == 2 and "Nick P signed out" in lines[1]
        assert any("exported the log" in x["text"] for x in adm("GET", "/api/log?cats=settings,system,users,logins")[1]["rows"])
    finally:
        srv.shutdown()
