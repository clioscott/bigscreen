"""DriveBC history: every event seen is logged, changes noted, cleared events marked ended."""

import pytest

from hub.bc import road_history as rh


@pytest.fixture(autouse=True)
def _fresh_log(tmp_path, monkeypatch):
    monkeypatch.setattr(rh, "PATH", tmp_path / "history" / "drivebc.json")


def ev(iid, **kw):
    base = {"id": iid, "type": "INCIDENT", "kind": "crash", "severity": "MAJOR", "closed": False, "category": "majorEvents",
            "road": "Highway 1", "direction": "EASTBOUND", "description": "Vehicle incident.",
            "geometry": {"type": "Point", "points": [[-123.0, 49.2]]}, "created": 1000.0}
    return {**base, **kw}


def test_records_every_event_and_which_made_the_wall():
    rh.record([ev("A"), ev("B", type="CONSTRUCTION", kind="construction")], ["A"], now=2000, took_over=["A"])
    log = rh.load()["events"]
    assert set(log) == {"A", "B"}
    assert log["A"]["shown"] and log["A"]["took_over"] and log["A"]["active"]
    assert not log["B"]["shown"] and log["B"]["group"] == "construction"
    assert log["A"]["centre"] == [-123.0, 49.2] and log["A"]["first_seen"] == 2000


def test_changes_and_end():
    rh.record([ev("A")], [], now=2000)
    rh.record([ev("A", closed=True, description="Highway closed.")], ["A"], now=2120)
    rh.record([ev("A", closed=True, description="Highway closed.")], ["A"], now=2240)   # no change → nothing noted
    e = rh.load()["events"]["A"]
    assert e["changes"] == [{"at": 2120, "closed": True, "description": "Highway closed."}]
    assert e["group"] == "closure" and e["ever_closed"] and e["shown"]
    rh.record([ev("B")], [], now=2360)                              # first miss: still ongoing
    assert rh.load()["events"]["A"]["active"]
    rh.record([ev("B")], [], now=2480)                              # second miss: cleared from the first
    e = rh.load()["events"]["A"]
    assert not e["active"] and e["ended"] == 2360 and e["last_seen"] == 2240


def test_one_miss_or_empty_reply_clears_nothing():
    rh.record([ev("A"), ev("B")], [], now=2000)
    rh.record([ev("B")], [], now=2120)                              # a short reply
    rh.record([], [], now=2240)                                     # an empty reply
    rh.record([], [], now=2360)
    rh.record([ev("A"), ev("B")], [], now=2480)
    e = rh.load()["events"]["A"]
    assert e["active"] and "ended" not in e and "missed" not in e and "miss_at" not in e


def test_back_after_clearing_drops_the_old_end():
    rh.record([ev("A"), ev("B")], [], now=2000)
    rh.record([ev("B")], [], now=2120)
    rh.record([ev("B")], [], now=2240)
    assert rh.load()["events"]["A"]["ended"] == 2120
    rh.record([ev("A"), ev("B")], [], now=2360)
    e = rh.load()["events"]["A"]
    assert e["active"] and "ended" not in e


def test_gap_in_fetches_ends_open_events_at_their_last_sighting():
    rh.record([ev("A"), ev("B")], [], now=2000)
    later = 2000 + rh.GAP_SEC + 600                                 # e.g. the screen was off
    shown = {e["id"]: e for e in rh.listing(now=later)["events"]}
    assert not shown["A"]["active"] and shown["A"]["ended"] == 2000
    rh.record([ev("B")], [], now=later)
    log = rh.load()["events"]
    assert not log["A"]["active"] and log["A"]["ended"] == 2000
    assert log["B"]["active"] and "ended" not in log["B"]


def test_listing_order_range_and_pruning():
    day = 86400
    rh.record([ev("old", created=0)], [], now=day)
    rh.record([ev("mid", created=0)], [], now=20 * day)
    rh.record([ev("live", created=30 * day)], [], now=30 * day)
    got = rh.listing(now=30 * day)["events"]
    assert [e["id"] for e in got] == ["live", "mid", "old"]
    assert [e["id"] for e in rh.listing(days=7, now=30 * day)["events"]] == ["live"]
    rh.record([], [], now=day + rh.KEEP_SEC + 1)                   # a year on: the oldest drops out
    assert "old" not in rh.load()["events"]


def test_category():
    assert rh.category({"category": "futureEvents", "closed": True}) == "planned"
    assert rh.category({"closed": True, "type": "CONSTRUCTION"}) == "closure"
    assert rh.category({"type": "WEATHER_CONDITION"}) == "condition"
    assert rh.category({"type": "SPECIAL_EVENT"}) == "other"
