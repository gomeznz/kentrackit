"""Status codes: names, and radios that say they were switched on or off."""
import os
import sys
import tempfile
import time

import pytest

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from radio_avl import config as config_mod
from radio_avl.main import App
from test_hub import frame


def status_frame(unit, code, seq=1):
    return f"gE{unit}U00100{code}".encode() + f"{seq:02d}".encode()


@pytest.fixture()
def app():
    d = tempfile.mkdtemp()
    a = App(config_mod.merge(config_mod.DEFAULTS, {"data_dir": d}), os.path.join(d, "config.json"), "replay")
    a.update_settings({"statuses": {"codes": [{"code": "201", "label": "On scene"}, {"code": "210", "means": "on"},
                                              {"code": "211", "label": "Radio off", "means": "off"}]}})
    return a


def test_power_on_off_and_names(app):
    t = time.time()
    app.handle(status_frame("U00005", "210"), t)             # switched on, never sent GPS
    u = app.store.unit("U00005")
    assert u["power"] == "on" and u["status_code"] == "210"
    app.handle(status_frame("U00005", "211"), t + 60)
    assert app.store.unit("U00005")["power"] == "off"
    # a position report from a radio that said it was off: it's on again (state not known for sure)
    app.handle(frame("U00005", "4624.0000", 3, "201")[1:-1], t + 120)
    u = app.store.unit("U00005")
    assert u["power"] == "" and u["status_code"] == "201"
    events = [e["detail"] for e in app.store.events(20) if e["kind"] == "status"]
    assert "status 201 (On scene)" in events and any("211 (Radio off)" in e for e in events)
    # the same status on the next report isn't logged again
    n = len(app.store.events(50))
    app.handle(frame("U00005", "4624.1000", 4, "201")[1:-1], t + 180)
    assert len([e for e in app.store.events(50) if e["kind"] == "status"]) == len([e for e in app.store.events(50)[-n:] if e["kind"] == "status"])
    assert app.cfg["statuses"]["codes"][1]["label"] == "Switched on"


def test_status_settings_are_checked(app):
    for bad in ([{"code": "abc", "label": "x"}], [{"code": "201", "label": "a"}, {"code": "201", "label": "b"}],
                [{"code": "202", "label": ""}], [{"code": "224", "label": "Clash with emergency"}],
                [{"code": "203", "label": "x", "means": "maybe"}]):
        with pytest.raises(config_mod.Invalid):
            app.update_settings({"statuses": {"codes": bad}})
