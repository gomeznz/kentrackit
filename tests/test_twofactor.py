"""Two-factor sign-in: codes, backup codes, the company's policy, resets, and the hub's own admins."""
import os
import sys
import tempfile
import time

import pytest

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from radio_avl import config as config_mod
from radio_avl import twofactor, web
from radio_avl.auth import reset_password
from radio_avl.main import App
from test_hub import Client, add, free_port, make_hub


def now_code(secret, offset=0):
    return twofactor.code_at(secret, int(time.time() // 30) + offset)


def test_known_answer():
    # RFC 6238 test vector (SHA-1, key "12345678901234567890"), truncated to 6 digits
    assert twofactor.code_at("GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ", 59 // 30) == "287082"
    assert twofactor.code_at("GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ", 1111111109 // 30) == "081804"


@pytest.fixture()
def box():
    d = tempfile.mkdtemp()
    cfg = config_mod.merge(config_mod.DEFAULTS, {"data_dir": d, "web": {"host": "127.0.0.1", "port": free_port()}})
    app = App(cfg, os.path.join(d, "config.json"), "replay")
    app.auth.save_user({"username": "admin", "password": "password123", "role": "admin"})
    app.auth.save_user({"username": "viewer", "password": "password123", "role": "viewer"})
    srv = web.serve(app)
    yield app, f"http://127.0.0.1:{app.cfg['web']['port']}"
    srv.shutdown()


def login(base, user, code=None):
    c = Client(base)
    body = {"username": user, "password": "password123"}
    if code:
        body["code"] = code
    return c, c("POST", "/api/login", body)


def enable(c):
    r = c("POST", "/api/2fa/start", {"password": "password123"})[1]
    done = c("POST", "/api/2fa/confirm", {"code": now_code(r["secret"])})[1]
    return r["secret"], done["backup_codes"]


def test_setup_and_sign_in(box):
    app, base = box
    c, (code, _) = login(base, "admin")
    assert code == 200
    assert c("POST", "/api/2fa/start", {"password": "wrong"})[0] == 400
    r = c("POST", "/api/2fa/start", {"password": "password123"})[1]
    assert r["uri"].startswith("otpauth://totp/KenTrackIt") and "secret=" + r["secret"] in r["uri"]
    assert c("POST", "/api/2fa/confirm", {"code": "000000"})[0] == 400
    assert login(base, "admin")[1][0] == 200                                   # not on until confirmed
    codes = c("POST", "/api/2fa/confirm", {"code": now_code(r["secret"])})[1]["backup_codes"]
    assert len(codes) == 10 and c("GET", "/api/2fa")[1] == {"on": True, "backup_left": 10, "policy": "optional", "must": False}

    _, (st, body) = login(base, "admin")
    assert st == 401 and body["two_factor"] is True                             # password right: now the code
    assert login(base, "admin", "123456")[1][0] == 401
    used = now_code(r["secret"], 1)
    assert login(base, "admin", used)[1][0] == 200
    assert login(base, "admin", used)[1][0] == 401                              # a code works once
    assert login(base, "admin", codes[0])[1][0] == 200                          # a backup code
    assert login(base, "admin", codes[0])[1][0] == 401                          # also once
    assert c("GET", "/api/2fa")[1]["backup_left"] == 9
    # a password alone no longer works for scripts either
    import base64
    hdr = {"Authorization": "Basic " + base64.b64encode(b"admin:password123").decode()}
    assert Client(base)("GET", "/api/units", headers=hdr)[0] == 401
    # new backup codes replace the old ones; turning it off needs the password
    new = c("POST", "/api/2fa/backup-codes", {"password": "password123"})[1]["backup_codes"]
    assert login(base, "admin", codes[1])[1][0] == 401 and login(base, "admin", new[0])[1][0] == 200
    assert c("POST", "/api/2fa/off", {"password": "nope"})[0] == 400
    assert c("POST", "/api/2fa/off", {"password": "password123"})[0] == 200
    assert login(base, "admin")[1][0] == 200


def test_required_by_the_administrator(box):
    app, base = box
    a, _ = login(base, "admin")
    v, _ = login(base, "viewer")
    assert v("POST", "/api/settings", {"security": {"two_factor": "all"}})[0] == 403
    assert a("POST", "/api/settings", {"security": {"two_factor": "admins"}})[0] == 200
    assert v("GET", "/api/units")[0] == 200                                    # viewers unaffected
    r = a("GET", "/api/units")
    assert r[0] == 403 and r[1]["must_set_up_2fa"] is True                      # the admin must set up first
    assert a("GET", "/api/me")[1]["must_set_up_2fa"] is True
    enable(a)
    assert a("GET", "/api/units")[0] == 200
    assert "requires" in a("POST", "/api/2fa/off", {"password": "password123"})[1]["error"]
    assert a("POST", "/api/settings", {"security": {"two_factor": "all"}})[0] == 200
    assert v("GET", "/api/units")[0] == 403
    secret, _ = enable(v)
    assert v("GET", "/api/units")[0] == 200
    # a lost phone: the administrator resets it, and with "all" they set it up again at next sign-in
    vid = app.auth.by_name("viewer")["id"]
    assert v("POST", f"/api/users/{vid}/2fa-reset", {})[0] == 403
    assert a("POST", f"/api/users/{vid}/2fa-reset", {})[0] == 200
    v2, (st, _) = login(base, "viewer")
    assert st == 200 and v2("GET", "/api/units")[0] == 403
    with pytest.raises(config_mod.Invalid):
        app.update_settings({"security": {"two_factor": "sometimes"}})


def test_command_line_reset_clears_it(box):
    app, base = box
    a, _ = login(base, "admin")
    enable(a)
    out = []
    assert reset_password(os.path.join(app.cfg["data_dir"], "avl.db"), "admin", "password123", out.append) == 0
    assert any("two-factor" in line for line in out)
    assert login(base, "admin")[1][0] == 200


def test_hub_admins_and_companies():
    hub, srv, base, asi = make_hub()
    try:
        add(asi, "Council", "council", "cadmin", "password123")
        r = asi("POST", "/hub/api/2fa/start", {"password": "password123"})[1]
        assert asi("POST", "/hub/api/2fa/confirm", {"code": now_code(r["secret"])})[0] == 200
        other = Client(base)
        st, body = other("POST", "/hub/api/login", {"username": "alex", "password": "password123"})
        assert st == 401 and body["two_factor"]
        assert other("POST", "/hub/api/login", {"username": "alex", "password": "password123", "code": now_code(r["secret"], 1)})[0] == 200
        # a company user's two-factor works through the hub's shared sign-in page
        c = Client(base)
        c("POST", "/api/login", {"username": "cadmin", "password": "password123"})
        s2 = c("POST", "/api/2fa/start", {"password": "password123"})[1]["secret"]
        c("POST", "/api/2fa/confirm", {"code": now_code(s2)})
        st, body = Client(base)("POST", "/api/login", {"username": "cadmin", "password": "password123"})
        assert st == 401 and body["two_factor"]
        assert Client(base)("POST", "/api/login", {"username": "cadmin", "password": "password123", "code": now_code(s2, 1)})[0] == 200
        # ASI's support sessions still open
        assert asi("POST", "/hub/api/companies/council/support", {})[0] == 200
        assert asi("POST", "/api/settings", {"security": {"two_factor": "all"}})[0] == 200
        assert asi("GET", "/api/units")[0] == 200
    finally:
        hub.shutdown()
        srv.shutdown()
