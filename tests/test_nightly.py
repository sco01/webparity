# SPDX-License-Identifier: BSD-2-Clause
from webparity import nightly
from webparity.db import DB


def test_summary_text(tmp_path):
    db = DB(tmp_path / "webparity.db")
    text = nightly.summary_text(
        db,
        {
            "build": {"commit": "0123456789abcdef", "date": "2026-11-21 01:12"},
            "canary": {"pages": 29, "failed": {}, "noisy": {}, "seconds": 80},
            "retire": {"candidates_gone": ["a", "b"], "sites_dead": [], "seconds": 1},
            "verify": {"error": "boom", "traceback": "...", "seconds": 0},
            "failed_steps": ["verify"],
        },
    )
    assert text.splitlines()[0] == "Last 24 h: 0 visits, 0 sites, 0 new candidates."
    assert "Build: 0123456789ab 2026-11-21 01:12" in text
    assert "Canary: 29 of 29 pages OK" in text
    assert "retire: candidates_gone 2, sites_dead 0" in text
    assert "traceback" not in text and "Failed: verify" in text


def test_retire_keeps_filed_candidates(tmp_path):
    db = DB(tmp_path / "webparity.db")
    for sig, status in (("crash:a", "new"), ("crash:b", "filed"), ("crash:c", "investigating")):
        db.x(
            "INSERT INTO candidates (signature, first_seen, last_seen, sites, status) VALUES (?, '', '', 1, ?)",
            (sig, status),
        )
    assert nightly.step_retire({}, db, {})["candidates_gone"] == 2
    status = {r["signature"]: r["status"] for r in db.q("SELECT signature, status FROM candidates")}
    assert status == {"crash:a": "gone", "crash:b": "filed", "crash:c": "gone"}


def test_prune_deletes_old_recordings_but_keeps_investigated_ones(tmp_path):
    db = DB(tmp_path / "webparity.db")
    db.x(
        "INSERT INTO candidates (signature, first_seen, last_seen, sites, status)"
        " VALUES ('crash:x', '', '', 1, 'investigating')"
    )
    visits = {"old": "2000-01-01 00:00:00", "kept": "2000-01-01 00:00:00", "new": "2999-01-01 00:00:00"}
    for vid, started in visits.items():
        path = tmp_path / vid
        path.mkdir()
        (path / "recording.warc.gz").write_bytes(b"x" * 10)
        db.x(
            "INSERT INTO visits (id, site, url, started, path, recording)"
            " VALUES (?, 1, 'https://example.com/', ?, ?, 1)",
            (vid, started, str(path)),
        )
    db.x("INSERT INTO findings (visit, site, signature, category) VALUES ('kept', 1, 'crash:x', 'error')")
    result = nightly.step_prune({}, db, nightly._settings({}))
    assert result["recordings_deleted"] == 1
    assert not (tmp_path / "old" / "recording.warc.gz").exists()
    assert (tmp_path / "kept" / "recording.warc.gz").exists() and (tmp_path / "new" / "recording.warc.gz").exists()
    flags = {r["id"]: r["recording"] for r in db.q("SELECT id, recording FROM visits")}
    assert flags == {"old": 0, "kept": 1, "new": 1}
    assert nightly.step_prune({}, db, {"recording_days": 0})["recordings_deleted"] == 0
