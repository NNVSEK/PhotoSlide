"""Settings storage, upgrades of old databases, and the upload pre-check."""
from app import db, photos, uploads


def test_settings_round_trip():
    db.set_setting("seconds", "17")
    assert db.get_setting("seconds") == "17"


def test_default_settings_exist():
    for key in ("layout", "transition", "show_clock", "clock_color", "dual_clock"):
        assert db.get_setting(key) is not None, key


def test_init_is_safe_to_run_again():
    db.init()
    db.init()
    assert db.get_setting("casting_removed") == "1"


def test_old_tv_casting_data_is_cleaned_up():
    with db.tx() as c:
        c.execute("CREATE TABLE IF NOT EXISTS tvs (id INTEGER PRIMARY KEY, name TEXT, rule_id INTEGER)")
        cur = c.execute("INSERT INTO ip_rules(cidr, action, scope, label, enabled, created_at) "
                        "VALUES ('192.168.1.77/32','allow','slideshow','TV: Living room',1,0)")
        tv_rule = cur.lastrowid
        c.execute("INSERT INTO ip_rules(cidr, action, scope, label, enabled, created_at) "
                  "VALUES ('192.168.1.0/24','allow','both','Home LAN',1,0)")
        c.execute("INSERT INTO tvs(name, rule_id) VALUES ('Living room', ?)", (tv_rule,))
    db.set_setting("casting_removed", "0")
    db.init()
    labels = [r["label"] for r in db.query("SELECT label FROM ip_rules")]
    assert "TV: Living room" not in labels and "Home LAN" in labels
    assert not db.query_one("SELECT name FROM sqlite_master WHERE type='table' AND name='tvs'")


def test_unsafe_file_names_are_cleaned():
    assert photos._safe_name("../../etc/passwd") == "passwd"
    assert photos._safe_name("..\\..\\Windows\\win.ini") == "win.ini"
    assert "/" not in photos._safe_name("a/b/<script>.jpg")
    assert photos._safe_name("...") == "photo"


def test_upload_check_statuses():
    res = uploads.check({"files": [
        {"name": "beach.jpg", "size": 100},
        {"name": "notes.txt", "size": 5},
        {"name": "beach.jpg", "size": 100},
        {"name": "BEACH.JPG", "size": 999},
        {"name": "IMG_0001.HEIC", "size": 50},
    ]})["files"]
    status = [f["status"] for f in res]
    assert status[0] == "new"
    assert status[1] == "unsupported"
    assert status[2] == "same_batch", "the same file picked twice"
    assert status[3] == "clash", "same name, different file"
    assert res[3]["suggest"].lower() != "beach.jpg"
    assert status[4] == "new", "iPhone HEIC photos are accepted"


def test_upload_check_limit():
    import pytest
    from fastapi import HTTPException
    with pytest.raises(HTTPException):
        uploads.check({"files": [{"name": f"{i}.jpg", "size": 1} for i in range(uploads.MAX_CHECK + 1)]})
