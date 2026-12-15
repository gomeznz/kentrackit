"""Radio sign-out: names on radios, one radio each, hand-overs, the board link and the hosted switch."""
import os
import sys
import tempfile
import time

import pytest

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from radio_avl import config as config_mod
from radio_avl import web
from radio_avl.main import App
from radio_avl.radios import RadioError
from test_hub import Client, add, free_port, make_hub


@pytest.fixture()
def box():
    d = tempfile.mkdtemp()
    cfg = config_mod.merge(config_mod.DEFAULTS, {"data_dir": d, "web": {"host": "127.0.0.1", "port": free_port()}})
    app = App(cfg, os.path.join(d, "config.json"), "replay")
    for uid, alias in (("U00001", ""), ("U00002", "Spare 2"), ("U00003", "")):
        app.store.set_unit(uid, alias=alias)
    app.update_settings({"radios": {"enabled": True}})
    return app


def crew(app, *names):
    return [app.radios.save_crew({"name": n})["id"] for n in names]


def alias(app, uid):
    return app.store.unit(uid)["alias"]


def test_sign_out_names_the_radio_and_keeps_its_id(box):
    app = box
    alex, sam = crew(app, "Alex", "Sam")
    app.radios.sign_out("U00001", alex, "test")
    assert alias(app, "U00001") == "Alex (0001)"
    assert app.store.unit("U00001")["id"] == "U00001"
    # one radio each: taking another returns the first
    r = app.radios.sign_out("U00002", alex, "test")
    assert "0001 returned" in r["notes"][0]
    assert alias(app, "U00001") == "" and alias(app, "U00002") == "Alex (0002)"
    # Sam takes over 0002
    r = app.radios.sign_out("U00002", sam, "test")
    assert r["notes"] == ["taken over from Alex"] and alias(app, "U00002") == "Sam (0002)"
    assert app.radios.holding(alex) is None
    # back in: the radio's own name returns
    app.radios.sign_in("U00002", "test")
    assert alias(app, "U00002") == "Spare 2"
    with pytest.raises(RadioError):
        app.radios.sign_in("U00002", "test")
    hist = app.radios.history(0, time.time() + 10)
    assert [(h["name"], h["unit_id"]) for h in hist][:3] == [("Sam", "U00002"), ("Alex", "U00002"), ("Alex", "U00001")]
    assert hist[1]["in_by"] == "handed to Sam"


def test_rename_and_remove_while_out(box):
    app = box
    (alex,) = crew(app, "Alex")
    app.radios.sign_out("U00003", alex, "test")
    # an administrator renames the radio while it's out: it shows when the radio comes back
    assert app.radios.renamed("U00003", "Truck 3") == "Alex (0003)"
    # saving with the holder's name still in the box doesn't make that the radio's own name
    assert app.radios.renamed("U00003", "Alex (0003)") == "Alex (0003)"
    assert app.radios.own_names()["U00003"] == {"own_name": "Truck 3", "signed_out_to": "Alex"}
    app.radios.save_crew({"name": "Alex Gordon"}, alex)
    assert alias(app, "U00003") == "Alex Gordon (0003)"
    app.radios.remove_crew(alex, "test")
    assert alias(app, "U00003") == "Truck 3"
    assert app.radios.crew() == []
    with pytest.raises(RadioError):
        app.radios.save_crew({"name": "  "})


def test_bank_and_end_of_shift(box):
    app = box
    app.update_settings({"radios": {"units": "1 0003 U00009", "auto_return_h": 12}})
    assert app.cfg["radios"]["units"] == ["U00001", "U00003", "U00009"]
    ids = [r["unit"] for r in app.radios.board()["radios"]]
    assert ids == ["U00001", "U00003", "U00009"]
    (alex,) = crew(app, "Alex")
    with pytest.raises(RadioError):
        app.radios.sign_out("U00002", alex, "test")          # not on the board
    app.radios.sign_out("U00009", alex, "test")              # never heard yet: still fine
    assert alias(app, "U00009") == "Alex (0009)"
    with app.store.lock, app.store.db:
        app.store.db.execute("UPDATE radio_signouts SET out_t = out_t - 13 * 3600")
    app.radios.tick()
    assert alias(app, "U00009") == "" and app.radios.open_signouts() == {}
    assert app.radios.history(0, time.time() + 10)[0]["in_by"] == "automatically after 12 h"


def test_board_link_and_permissions(box):
    app = box
    srv = web.serve(app)
    base = f"http://127.0.0.1:{app.cfg['web']['port']}"
    try:
        app.auth.save_user({"username": "admin", "password": "password123", "role": "admin"})
        app.auth.save_user({"username": "firey", "password": "password123", "role": "viewer"})
        adm, v, anon = Client(base), Client(base), Client(base)
        adm("POST", "/api/login", {"username": "admin", "password": "password123"})
        v("POST", "/api/login", {"username": "firey", "password": "password123"})
        assert adm("GET", "/api/config")[1]["radios"] is True
        alex = adm("POST", "/api/radios/crew", {"name": "Alex"})[1]["id"]
        assert v("POST", "/api/radios/crew", {"name": "Nope"})[0] == 403      # viewers don't manage the list
        assert v("POST", "/api/radios/out", {"unit": "U00001", "crew_id": alex})[1]["name"] == "Alex"
        assert adm("GET", "/api/units")[1][0]["alias"] == "Alex (0001)"
        # the station tablet
        assert anon("GET", "/api/radios")[0] == 401
        key = adm("POST", "/api/radios/board-key", {})[1]["key"]
        b = anon("GET", "/api/radios?key=" + key)[1]
        assert b["board"] is True and b["can_manage"] is False and len(b["radios"]) == 3
        assert anon("POST", "/api/radios/in?key=" + key, {"unit": "U00001"})[1]["ok"]
        assert anon("GET", "/api/units?key=" + key)[0] == 401                 # the board link opens nothing else
        assert anon("GET", "/api/radios/history?key=" + key)[0] == 401
        csv = adm("GET", "/api/radios/history.csv")[1].decode()
        assert "0001,U00001,Alex" in csv
        assert adm("DELETE", "/api/radios/board-key")[0] == 200
        assert anon("GET", "/api/radios?key=" + key)[0] == 401
        assert v("POST", "/api/radios/status", {"unit": "U00003", "tag": "Out of service"})[0] == 403
        assert adm("POST", "/api/radios/status", {"unit": "U00003", "tag": "Out of service"})[1]["ok"]
        # renaming through the units page while it's out
        v("POST", "/api/radios/out", {"unit": "U00002", "crew_id": alex})
        assert adm("POST", "/api/units/U00002", {"alias": "Spare two"})[1]["alias"] == "Alex (0002)"
        v("POST", "/api/radios/in", {"unit": "U00002"})
        assert alias(app, "U00002") == "Spare two"
        # turned off: the board goes away
        app.update_settings({"radios": {"enabled": False}})
        assert v("POST", "/api/radios/out", {"unit": "U00001", "crew_id": alex})[0] == 400
    finally:
        srv.shutdown()


def test_hosted_switch_and_board_link():
    hub, srv, base, asi = make_hub()
    try:
        add(asi, "Airport Fire", "afs", "afsadmin", "password123")
        add(asi, "Acme", "acme", "acmeadmin", "password123")
        c = Client(base)
        c("POST", "/api/login", {"username": "afsadmin", "password": "password123"})
        assert c("POST", "/api/settings", {"radios": {"enabled": True}})[0] == 400       # ASI's switch
        assert c("POST", "/api/radios/crew", {"name": "Alex"})[0] == 200
        assert asi("POST", "/hub/api/companies/afs", {"radios": True})[0] == 200
        assert [x["radios"] for x in asi("GET", "/hub/api/companies")[1]["companies"] if x["slug"] == "afs"] == [True]
        afs = hub.app("afs")
        afs.store.set_unit("U00001")
        key = c("POST", "/api/radios/board-key", {})[1]["key"]
        assert key.startswith("afs~rb_")
        anon = Client(base)
        b = anon("GET", "/api/radios?key=" + key)[1]
        assert [r["unit"] for r in b["radios"]] == ["U00001"] and b["crew"][0]["name"] == "Alex"
        assert anon("POST", "/api/radios/out?key=" + key, {"unit": "U00001", "crew_id": b["crew"][0]["id"]})[1]["ok"]
        assert afs.store.unit("U00001")["alias"] == "Alex (0001)"
        assert anon("GET", "/api/radios?key=acme~rb_guess")[0] == 401
        assert asi("POST", "/hub/api/companies/afs", {"radios": False})[0] == 200
        assert anon("GET", "/api/radios?key=" + key)[0] == 401
    finally:
        hub.shutdown()
        srv.shutdown()


def test_status_tags(box):
    app = box
    app.update_settings({"radios": {"labels": {"free": "In the rack"}, "tags": "Out of service, In repair,  in repair ,"}})
    assert app.cfg["radios"]["tags"] == ["Out of service", "In repair"]
    alex, sam = crew(app, "Alex", "Sam")
    app.radios.sign_out("U00001", alex, "test")
    # marking a radio that's out returns it and takes it off the board
    app.radios.set_status("U00001", "In repair", "battery fault", "admin")
    assert alias(app, "U00001") == "" and app.radios.holding(alex) is None
    b = app.radios.board()
    r1 = next(r for r in b["radios"] if r["unit"] == "U00001")
    assert r1["status"]["tag"] == "In repair" and r1["status"]["note"] == "battery fault" and r1["holder"] is None
    assert b["labels"] == {"free": "In the rack", "assigned": "Assigned"}
    with pytest.raises(RadioError, match="In repair"):
        app.radios.sign_out("U00001", sam, "test")
    app.radios.set_status("U00001", "", "", "admin")
    app.radios.sign_out("U00001", sam, "test")
    assert alias(app, "U00001") == "Sam (0001)"
    with pytest.raises(config_mod.Invalid):
        app.update_settings({"radios": {"labels": {"free": " "}}})


JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 200          # starts like a JPEG: that's all the server checks


def test_crew_photos(box):
    """A photo per person: managers set it, anyone who can see the board (the station tablet
    included) can look at it, and the board says who has one so the rest get initials."""
    import base64
    app = box
    srv = web.serve(app)
    base = f"http://127.0.0.1:{app.cfg['web']['port']}"
    b64 = lambda raw: base64.b64encode(raw).decode()
    try:
        app.auth.save_user({"username": "admin", "password": "password123", "role": "admin"})
        app.auth.save_user({"username": "firey", "password": "password123", "role": "viewer"})
        adm, v, anon = Client(base), Client(base), Client(base)
        adm("POST", "/api/login", {"username": "admin", "password": "password123"})
        v("POST", "/api/login", {"username": "firey", "password": "password123"})
        corey = adm("POST", "/api/radios/crew", {"name": "Corey D"})[1]["id"]
        nick = adm("POST", "/api/radios/crew", {"name": "Nick P"})[1]["id"]
        url = f"/api/radios/crew/{corey}/photo"
        assert adm("GET", url)[0] == 404
        assert [c["photo"] for c in adm("GET", "/api/radios")[1]["crew"]] == [None, None]
        # only managers set photos, and only real, small pictures are taken
        assert v("POST", url, {"image": b64(JPEG)})[0] == 403
        assert adm("POST", url, {"image": b64(b"<svg onload=alert(1)>")})[0] == 400
        assert adm("POST", url, {"image": "not base64!"})[0] == 400
        assert adm("POST", url, {"image": b64(JPEG + b"\x00" * 70_000)})[0] == 400
        assert adm("POST", "/api/radios/crew/999/photo", {"image": b64(JPEG)})[0] == 400
        code, r = adm("POST", url, {"image": b64(JPEG)})
        assert code == 200 and r["photo"]
        crew_now = {c["name"]: c["photo"] for c in adm("GET", "/api/radios")[1]["crew"]}
        assert crew_now["Corey D"] == r["photo"] and crew_now["Nick P"] is None
        assert v("GET", url)[1] == JPEG
        # the station tablet sees photos, and can't change them
        assert anon("GET", url)[0] == 401
        key = adm("POST", "/api/radios/board-key", {})[1]["key"]
        assert anon("GET", url + "?v=1&key=" + key)[1] == JPEG
        assert anon("POST", url + "?key=" + key, {"image": b64(JPEG)})[0] == 401
        assert anon("DELETE", url + "?key=" + key)[0] == 401
        assert anon("GET", url + "?key=wrong")[0] == 401
        # taken off again
        assert v("DELETE", url)[0] == 403
        assert adm("DELETE", url)[0] == 200 and adm("GET", url)[0] == 404
        # a person taken off the list doesn't keep their photo
        adm("POST", f"/api/radios/crew/{nick}/photo", {"image": b64(JPEG)})
        adm("DELETE", f"/api/radios/crew/{nick}")
        assert adm("GET", f"/api/radios/crew/{nick}/photo")[0] == 404
        assert app.store.db.execute("SELECT photo FROM crew WHERE id=?", (nick,)).fetchone()[0] is None
    finally:
        srv.shutdown()


def test_crew_photos_on_the_hosted_service():
    import base64
    hub, srv, base, asi = make_hub()
    try:
        add(asi, "Airport Fire", "afs", "afsadmin", "password123")
        add(asi, "Acme", "acme", "acmeadmin", "password123")
        assert asi("POST", "/hub/api/companies/afs", {"radios": True})[0] == 200
        c, other, anon = Client(base), Client(base), Client(base)
        c("POST", "/api/login", {"username": "afsadmin", "password": "password123"})
        other("POST", "/api/login", {"username": "acmeadmin", "password": "password123"})
        cid = c("POST", "/api/radios/crew", {"name": "Corey D"})[1]["id"]
        url = f"/api/radios/crew/{cid}/photo"
        assert c("POST", url, {"image": base64.b64encode(JPEG).decode()})[0] == 200
        key = c("POST", "/api/radios/board-key", {})[1]["key"]
        assert anon("GET", url + "?key=" + key)[1] == JPEG          # the tablet's link finds its company
        assert other("GET", url)[0] == 404                           # another company has no such person
        assert anon("GET", url + "?key=acme~rb_guess")[0] == 401
    finally:
        hub.shutdown()
        srv.shutdown()


def test_who_can_silence_and_acknowledge_an_emergency(box):
    """For compliance a viewer can't make an emergency alarm go quiet unrecorded: they have no
    "silence", only "acknowledge" (their name goes on it). Dispatchers and administrators have both.
    A viewer still can't acknowledge ordinary alerts."""
    app = box
    srv = web.serve(app)
    base = f"http://127.0.0.1:{app.cfg['web']['port']}"
    try:
        app.auth.save_user({"username": "admin", "password": "password123", "role": "admin"})
        app.auth.save_user({"username": "disp", "password": "password123", "role": "dispatcher"})
        app.auth.save_user({"username": "wall", "password": "password123", "role": "viewer", "display_name": "Wall screen"})
        app.auth.save_user({"username": "narrow", "password": "password123", "role": "viewer", "units": ["U00009"]})
        c = {}
        for u in ("admin", "disp", "wall", "narrow"):
            c[u] = Client(base)
            c[u]("POST", "/api/login", {"username": u, "password": "password123"})
        perms = lambda u: set(c[u]("GET", "/api/me")[1]["perms"])
        assert {"ack", "ack_emergency", "silence"} <= perms("admin") and {"ack", "ack_emergency", "silence"} <= perms("disp")
        assert "ack_emergency" in perms("wall") and not {"ack", "silence"} & perms("wall")

        emerg = app.alerts.raise_alert("emergency", "EMERGENCY from Truck 1", "U00001")["id"]
        zone = app.alerts.raise_alert("enter", "Truck 1 entered Depot", "U00001")["id"]
        late = app.alerts.raise_alert("overdue", "Truck 2 overdue", "U00002")["id"]
        # a viewer: not ordinary alerts, and "acknowledge all" takes only the emergency
        assert c["wall"]("POST", f"/api/alerts/{zone}/ack", {})[0] == 403
        assert c["wall"]("POST", f"/api/alerts/{late}/ack", {})[0] == 403
        # one limited to other units can't touch an emergency they can't see
        assert c["narrow"]("POST", f"/api/alerts/{emerg}/ack", {})[1]["ids"] == []
        assert c["narrow"]("POST", "/api/alerts/ack-all", {})[1]["ids"] == []
        code, r = c["wall"]("POST", "/api/alerts/ack-all", {})
        assert code == 200 and r["ids"] == [emerg]
        still_open = {a["id"] for a in app.store.alerts(True)}
        assert still_open == {zone, late}
        done = [a for a in app.store.alerts() if a["id"] == emerg][0]
        assert "by Wall screen" in done["ack_note"]           # their name is on it
        # the banner's own button (one alert, with a note) works for a viewer too
        e2 = app.alerts.raise_alert("emergency", "EMERGENCY from Truck 2", "U00002")["id"]
        assert c["wall"]("POST", f"/api/alerts/{e2}/ack", {"note": "Emergency acknowledged"})[1]["ids"] == [e2]
        # dispatchers still acknowledge everything
        assert sorted(c["disp"]("POST", "/api/alerts/ack-all", {})[1]["ids"]) == sorted([zone, late])
    finally:
        srv.shutdown()
