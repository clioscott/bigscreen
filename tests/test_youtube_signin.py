"""Signing the hub in to YouTube: tools/youtube_signin.py reads BigScreen's Firefox profile and hands the session to
the hub, which passes it to yt-dlp (hub/webcams.py _yt_dlp) and says on the Overview when YouTube refuses it."""

import sqlite3
import types

from hub import webcams as wc
from tools import youtube_signin as ys


def _profile(tmp_path, rows):
    con = sqlite3.connect(str(tmp_path / "cookies.sqlite"))
    con.execute("CREATE TABLE moz_cookies (host TEXT, path TEXT, isSecure INT, expiry INT, name TEXT, value TEXT, "
                "originAttributes TEXT)")
    con.executemany("INSERT INTO moz_cookies VALUES (?, ?, ?, ?, ?, ?, ?)", rows)
    con.commit()
    con.close()
    return tmp_path


def test_the_profiles_youtube_and_google_cookies_become_a_cookies_txt(tmp_path):
    p = _profile(tmp_path, [
        (".youtube.com", "/", 1, 1_900_000_000, "SAPISID", "abc", ""),
        (".google.com", "/", 1, 1_900_000_000_000, "SID", "def", ""),            # (milliseconds, newer Firefox)
        ("accounts.google.com", "/", 1, 1_900_000_000, "LSID", "ghi", ""),
        (".example.com", "/", 0, 1_900_000_000, "x", "y", ""),                   # not YouTube's: left out
        (".youtube.com", "/", 1, 1_900_000_000, "PRIV", "z", "^privateBrowsingId=1"),   # a private window's
    ])
    rows = ys.read_cookies(p)
    assert sorted(r[4] for r in rows) == ["LSID", "SAPISID", "SID"]
    txt = ys.netscape(rows)
    assert txt.startswith("# Netscape HTTP Cookie File")
    lines = [l.split("\t") for l in txt.splitlines() if l and not l.startswith("#")]
    sid = next(l for l in lines if l[5] == "SID")
    assert sid == [".google.com", "TRUE", "/", "TRUE", "1900000000", "SID", "def"]
    lsid = next(l for l in lines if l[5] == "LSID")
    assert lsid[1] == "FALSE"                                                   # a host cookie: not for subdomains


def test_yt_dlp_gets_a_copy_of_the_session_when_there_is_one(monkeypatch, tmp_path):
    jar = tmp_path / "youtube-cookies.txt"
    seen = {}

    def run(cmd, **k):
        seen["cmd"] = cmd
        if "--cookies" in cmd:
            path = cmd[cmd.index("--cookies") + 1]
            seen["copy"] = open(path).read()
            seen["path"] = path
        return types.SimpleNamespace(returncode=0, stdout="{}", stderr="")
    monkeypatch.setattr(wc, "cookies_path", lambda: jar)
    monkeypatch.setattr(wc.subprocess, "run", run)
    wc._yt_dlp("-J", "u")
    assert "--cookies" not in seen["cmd"]                                       # not signed in: none
    jar.write_text("# Netscape HTTP Cookie File\n")
    wc._yt_dlp("-J", "u")
    assert seen["copy"].startswith("# Netscape") and seen["path"] != str(jar)   # a copy (yt-dlp writes it back)
    import os
    assert not os.path.exists(seen["path"])                                     # and gone afterwards


def test_signing_in_lets_the_hub_try_youtube_again_at_once(monkeypatch, tmp_path):
    monkeypatch.setattr(wc, "cookies_path", lambda: tmp_path / "youtube-cookies.txt")
    wc._yt_block.update(until=wc.time.time() + 600, why="Sign in to confirm you're not a bot")
    assert wc.youtube_state()["blocked_until"] is not None
    monkeypatch.setattr(wc, "lookup", lambda url, fresh=False: {"title": "Shibuya", "formats": [1, 2]})
    r = wc.youtube_check("https://www.youtube.com/watch?v=abcdefghijk")
    assert r["ok"] and r["title"] == "Shibuya" and r["blocked_until"] is None


def _jar(*names, value="v"):
    return "# Netscape HTTP Cookie File\n" + "".join(
        f".youtube.com\tTRUE\t/\tTRUE\t1900000000\t{n}\t{value}\n" for n in names)


def _session(monkeypatch, tmp_path, after, stderr="", code=0, meanwhile=None):
    """One run with a session signed in at t=1000: yt-dlp leaves ``after`` in its copy of the jar."""
    import os
    jar = tmp_path / "youtube-cookies.txt"
    jar.write_text(_jar("LOGIN_INFO", "SAPISID"))
    os.utime(jar, (1000, 1000))

    def run(cmd, **k):
        with open(cmd[cmd.index("--cookies") + 1], "w") as f:
            f.write(after)
        if meanwhile:
            jar.write_text(meanwhile)
        return types.SimpleNamespace(returncode=code, stdout="{}", stderr=stderr)
    monkeypatch.setattr(wc, "cookies_path", lambda: jar)
    monkeypatch.setattr(wc.subprocess, "run", run)
    monkeypatch.setitem(wc._yt_session, "ended", None)
    wc._yt_dlp("-J", "u")
    assert [p.name for p in tmp_path.iterdir()] == [jar.name]                   # nothing left beside it
    return jar


def test_cookies_youtube_renews_are_kept(monkeypatch, tmp_path):
    new = _jar("LOGIN_INFO", "SAPISID", "SIDCC", value="renewed")
    jar = _session(monkeypatch, tmp_path, new)
    assert jar.read_text() == new
    st = wc.youtube_state()
    assert st["signed_in_at"] == 1000 and not st["session_ended"]               # still the same sign-in


def test_an_ended_session_is_said_and_never_saved_over(monkeypatch, tmp_path):
    import os
    warn = "WARNING: [youtube] The provided YouTube account cookies are no longer valid. They have likely been rotated"
    jar = _session(monkeypatch, tmp_path, _jar("GPS"), stderr=warn)             # (the lookup itself worked)
    assert "LOGIN_INFO" in jar.read_text()
    monkeypatch.setattr(wc, "_yt_block", {"until": 0.0})
    assert wc.youtube_state()["session_ended"] and wc.youtube_state()["blocked_until"] is None
    jar.write_text(_jar("LOGIN_INFO", "SAPISID", value="new"))                  # signed in again
    os.utime(jar, (2000, 2000))
    assert not wc.youtube_state()["session_ended"]


def test_a_signed_out_jar_or_a_failed_run_is_not_kept(monkeypatch, tmp_path):
    assert "LOGIN_INFO" in _session(monkeypatch, tmp_path, _jar("GPS")).read_text()
    new = _jar("LOGIN_INFO", "SAPISID", value="renewed")
    assert "renewed" not in _session(monkeypatch, tmp_path, new, code=1).read_text()


def test_a_new_sign_in_during_a_run_wins(monkeypatch, tmp_path):
    fresh = _jar("LOGIN_INFO", "SAPISID", value="fresh")
    jar = _session(monkeypatch, tmp_path, _jar("LOGIN_INFO", "SAPISID", value="renewed"), meanwhile=fresh)
    assert jar.read_text() == fresh


def test_the_error_is_found_among_warnings(monkeypatch):
    import pytest
    err = "WARNING: a\nERROR: [youtube] x: Sign in to confirm you're not a bot\nWARNING: b"
    monkeypatch.setattr(wc, "_yt_dlp", lambda *a, **k: types.SimpleNamespace(returncode=1, stdout="", stderr=err))
    monkeypatch.setattr(wc, "_yt_block", {"until": 0.0})
    with pytest.raises(wc.BotCheck):
        wc._lookup("https://www.youtube.com/watch?v=abcdefghijk", 5)


WARN = "WARNING: [youtube] The provided YouTube account cookies are no longer valid."


def test_a_run_on_older_cookies_doesnt_end_the_renewed_sign_in(monkeypatch, tmp_path):
    _session(monkeypatch, tmp_path, _jar("GPS"), stderr=WARN,
             meanwhile=_jar("LOGIN_INFO", "SAPISID", value="renewed"))
    assert wc._yt_session["ended"] is None


def test_a_good_run_clears_an_ended_sign_in(monkeypatch, tmp_path):
    jar = _session(monkeypatch, tmp_path, _jar("LOGIN_INFO", "SAPISID"))        # nothing renewed
    monkeypatch.setitem(wc._yt_session, "ended", 1000)
    assert wc.youtube_state()["session_ended"]
    monkeypatch.setattr(wc.subprocess, "run", lambda cmd, **k: types.SimpleNamespace(returncode=0, stdout="{}", stderr=""))
    wc._yt_dlp("-J", "u")
    assert not wc.youtube_state()["session_ended"] and jar.stat().st_mtime == 1000
