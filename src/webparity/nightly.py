# SPDX-License-Identifier: BSD-2-Clause
"""The nightly chain, run once a night after the Ladybird build (``webparity nightly``).

Steps, each recorded in the run summary and never stopping the chain unless the build is unusable:

1. ``build``: the build under test (``ladybird.build_info``); optionally run ``nightly.build_command`` first.
2. ``canary``: visit the canary pages (``webparity.canary``: our own pages that misbehave only in Ladybird), each with
   the signature it must produce. A missing signature means a detector or the collection broke.
3. ``regression``: visit the regression sites (shallow), and report error signatures that are new since the last run.
4. ``verify``: run filed issues' test cases against the new build.
5. ``watch``: refresh filed issues from GitHub (anonymous, read-only).
6. ``retire``: candidates whose signature no longer appears in any site's latest visit become ``gone``; sites that
   failed three times become ``dead``.
7. ``requeue``: candidate sites last visited more than ``nightly.recheck_days`` ago are queued again (new build).
8. ``prune``: delete the recordings (``recording.warc.gz``) of visits older than ``nightly.recording_days`` (0: keep
   them all), except the newest ``nightly.recordings_per_candidate`` of each candidate under investigation. A
   recording is 3-5 MB and the workers keep 30 GB a day (2026-12-19: the disk filled up); the rest of the bundle stays.
   Also delete the screenshots of visits older than ``nightly.screenshot_days`` (0: keep them all), except those of
   visits with a known difference or a candidate that is new, investigated, filed or known (2026-12-23: 360 GB of
   screenshots after a month, 13 GB more a day).
9. ``index``: write INDEX.md from the database.

The workers pause during the quiet hours, so the chain gets the CPU.
"""

from __future__ import annotations

import json
import logging
import subprocess
import time
import traceback

from webparity.db import DB

log = logging.getLogger("webparity.nightly")

DEFAULTS = {
    "build_command": "",
    "canary": [],  # extra pages besides the built-in ones: [{"url": ..., "expect": ["signature-prefix", ...]}]
    "regression_sites": [],
    "recheck_days": 7,
    "recording_days": 10,
    "recordings_per_candidate": 5,
    "screenshot_days": 10,
}


def _settings(config: dict) -> dict:
    return {**DEFAULTS, **(config.get("nightly") or {})}


def step_build(config, db, s):
    if s["build_command"]:
        r = subprocess.run(s["build_command"], shell=True, capture_output=True, text=True, timeout=4 * 3600)
        if r.returncode != 0:
            raise RuntimeError(f"build failed: {(r.stderr or r.stdout)[-300:]}")
    from webparity.visit import build_info

    return build_info(config) or {"note": "no build info file"}


def _visit_list(config, entries, deep: bool):
    from webparity.browsers import Handle
    from webparity.known import Known
    from webparity.proxy import Proxy
    from webparity.visit import visit

    cfg = json.loads(json.dumps(config))
    cfg["visit"]["deep"] = deep
    proxy = Proxy(cfg) if cfg["proxy"]["record"] else None
    handles = {}
    for name in cfg["browsers"]:
        h = Handle(
            name, cfg["endpoints"][name], proxy=proxy.chromium_settings() if proxy and name == "chromium" else None
        )
        h.start()
        handles[name] = h
    known = Known.from_config(cfg)
    try:
        for entry in entries:
            url = entry["url"] if isinstance(entry, dict) else entry
            yield entry, visit(url, cfg, handles, proxy=proxy, known=known)
            for h in list(handles.values()):
                if not h.alive():
                    h.stop()
                    h.start()
    finally:
        for h in handles.values():
            h.stop()


def step_canary(config, db, s):
    """The built-in canary pages (webparity.canary), plus any configured ones."""
    from webparity import canary

    base, server = canary.start_server()
    entries = canary.entries(base) + list(s["canary"] or [])
    cfg = json.loads(json.dumps(config))
    cfg["proxy"]["keep"] = "none"
    failed, noisy = {}, {}
    try:
        for entry, bundle in _visit_list(cfg, entries, deep=True):
            errors = [f["signature"] for f in bundle.data["findings"] if f["category"] == "error"]
            everything = [f["signature"] for f in bundle.data["findings"]]
            expect = entry.get("expect", [])
            if not expect and errors:  # the clean page must give no error finding
                noisy[entry.get("name", entry["url"])] = errors
            lost = [e for e in expect if not any(sig.startswith(e) for sig in everything)]
            if lost:
                failed[entry.get("name", entry["url"])] = {"expected": lost, "got": everything[:8]}
    finally:
        server.shutdown()
    result = {"pages": len(entries), "failed": failed, "noisy": noisy}
    if failed or noisy:
        raise RuntimeError(
            f"canary: {len(failed)} detectors silent, {len(noisy)} clean pages noisy: {json.dumps(result)[:600]}"
        )
    return result


REGRESSION_RUNS = 7


def step_regression(config, db, s):
    if not s["regression_sites"]:
        return {"skipped": "no regression sites configured"}
    # A signature is new only if none of the last REGRESSION_RUNS nights saw it on that site: many signatures come
    # and go from night to night (2026-12-04: nationalmap's layout findings, platsbanken's image-differs and an
    # arcgis sample's empty-iframe were each reported as new after one quiet night)
    previous = db.q(
        "SELECT summary FROM runs WHERE kind = 'nightly' AND status = 'ok' ORDER BY id DESC LIMIT ?", (REGRESSION_RUNS,)
    )
    history = [
        (json.loads(r["summary"]).get("regression") or {}).get("signatures", {}) for r in previous if r["summary"]
    ]
    before = history[0] if history else {}
    seen: dict[str, set] = {}
    for run in history:
        for url, sigs in run.items():
            seen.setdefault(url, set()).update(sigs)
    from webparity.detectors import page_unreached

    now_sigs, new, unreached = {}, {}, {}
    for entry, bundle in _visit_list(config, s["regression_sites"], deep=False):
        url = entry["url"] if isinstance(entry, dict) else entry
        error = page_unreached(bundle)
        if error:
            # Nothing was measured: keep the previous signatures, so the next run compares with a real visit
            # (2026-12-02: the run during a network outage stored no signatures, and the next run reported every
            # site's usual signatures as new)
            unreached[url] = error
            if url in before:
                now_sigs[url] = before[url]
            continue
        sigs = sorted(
            {f["signature"] for f in bundle.data["findings"] if f["category"] == "error" and not f.get("known")}
        )
        now_sigs[url] = sigs
        added = sorted(set(sigs) - seen.get(url, set(sigs)))
        if added:
            new[url] = added
    return {"sites": len(now_sigs), "new": new, "unreached": unreached, "signatures": now_sigs}


def step_verify(config, db, s):
    from webparity.issues.verify import verify

    results = verify(config, db)
    counts: dict[str, int] = {}
    for r in results:
        counts[r.get("result", "?")] = counts.get(r.get("result", "?"), 0) + 1
    return {
        "issues": len(results),
        "results": counts,
        "fixed": [r.get("number") for r in results if r.get("result") == "fixed"],
    }


def step_watch(config, db, s):
    from webparity.issues.github import watch

    changes = watch(config, db)
    return {"changed": [c for c in changes if c.get("number")], "errors": [c for c in changes if not c.get("number")]}


def step_retire(config, db, s):
    # A filed candidate keeps its status while its issue is open, even when no site shows it for a night: crashes come
    # and go, and one that came back would otherwise turn up as new (the issue's own state tells when it is fixed).
    gone = 0
    for r in db.q("SELECT signature FROM candidates WHERE status IN ('new', 'investigating')"):
        still = db.one(
            "SELECT 1 FROM findings f JOIN sites s ON s.last_visit = f.visit WHERE f.signature = ? LIMIT 1",
            (r["signature"],),
        )
        if still is None:
            db.x(
                "UPDATE candidates SET status = 'gone', note = COALESCE(note || ' · ', '') || ? WHERE signature = ?",
                (f"gone {time.strftime('%Y-%m-%d')}", r["signature"]),
            )
            gone += 1
    dead = db.x("UPDATE sites SET status = 'dead' WHERE status = 'failed' AND attempts >= 3").rowcount
    return {"candidates_gone": gone, "sites_dead": dead}


def step_requeue(config, db, s):
    n = db.requeue(
        "status = 'candidate' AND (visited IS NULL OR visited < datetime('now', 'localtime', ?))",
        (f"-{int(s['recheck_days'])} days",),
        priority=70,
    )
    failed = db.x("UPDATE sites SET status = 'queued' WHERE status = 'failed' AND attempts < 3").rowcount
    return {"candidates_requeued": n, "failed_requeued": failed}


def prune_screenshots(config, db, days: int, dry_run: bool = False) -> dict:
    """Deletes the screenshots of webparity's own visits older than ``days``, except those still needed."""
    from pathlib import Path

    if days <= 0:
        return {"screenshot_visits": 0, "note": "screenshot_days is 0: screenshots are kept"}
    root = Path(config["data_dir"]).resolve() / "visits"
    rows = db.q(
        "SELECT id, path FROM visits v WHERE source = 'webparity' AND screenshots = 1"
        " AND started < strftime('%Y-%m-%d %H:%M:%S', 'now', 'localtime', ?)"
        " AND id NOT IN (SELECT f.visit FROM findings f LEFT JOIN candidates c ON c.signature = f.signature"
        " WHERE f.known IS NOT NULL OR c.status IN ('new', 'investigating', 'filed', 'known', 'fixed?'))",
        (f"-{days} days",),
    )
    visits = files = freed = 0
    done: list[str] = []

    def mark() -> None:  # in batches: the first run covers a month of visits, and the workers use the database too
        if done and not dry_run:
            with db.tx():
                for visit in done:
                    db.x("UPDATE visits SET screenshots = 0 WHERE id = ?", (visit,))
        done.clear()

    for r in rows:
        folder = Path(r["path"] or "")
        if root not in folder.resolve().parents:
            log.warning("prune: %s is not in %s", folder, root)
            continue
        try:
            for png in folder.glob("*.png"):
                size = png.stat().st_size
                if not dry_run:
                    png.unlink()
                files += 1
                freed += size
        except OSError as exc:
            log.warning("prune: %s: %s", folder, exc)
            continue
        visits += 1
        done.append(r["id"])
        if len(done) >= 500:
            mark()
    mark()
    return {"screenshot_visits": visits, "screenshots_deleted": files, "screenshot_gb_freed": round(freed / 1e9, 1)}


def step_prune(config, db, s):
    return {
        **prune_recordings(db, s),
        **prune_screenshots(config, db, int(s.get("screenshot_days") or 0)),
    }


def prune_recordings(db, s) -> dict:
    days = int(s["recording_days"] or 0)
    if days <= 0:
        return {"recordings_deleted": 0, "note": "recording_days is 0: recordings are kept"}
    from pathlib import Path

    # Broad signatures (image-differs) are under investigation for weeks and appear on thousands of visits: keep a few
    keep = {
        r["visit"]
        for r in db.q(
            "SELECT visit FROM (SELECT f.visit,"
            " ROW_NUMBER() OVER (PARTITION BY f.signature ORDER BY v.started DESC) AS n"
            " FROM findings f JOIN candidates c ON c.signature = f.signature JOIN visits v ON v.id = f.visit"
            " WHERE c.status = 'investigating' AND v.recording = 1) WHERE n <= ?",
            (int(s["recordings_per_candidate"]),),
        )
    }
    rows = db.q(
        "SELECT id, path FROM visits WHERE recording = 1"
        " AND started < strftime('%Y-%m-%d %H:%M:%S', 'now', 'localtime', ?)",
        (f"-{days} days",),
    )
    deleted = freed = 0
    for r in rows:
        if r["id"] in keep:
            continue
        warc = Path(r["path"] or "") / "recording.warc.gz"
        try:
            size = warc.stat().st_size
            warc.unlink()
            deleted += 1
            freed += size
        except FileNotFoundError:
            pass
        except OSError as exc:
            log.warning("prune: %s: %s", warc, exc)
            continue
        db.x("UPDATE visits SET recording = 0 WHERE id = ?", (r["id"],))
    return {"recordings_deleted": deleted, "gb_freed": round(freed / 1e9, 1)}


def step_index(config, db, s):
    from pathlib import Path

    from webparity.issues.index import generate_index

    generate_index(config, db, write=True)
    return {"path": str(Path(config["data_dir"]) / "INDEX.md")}


STEPS = [
    ("build", step_build, True),
    ("canary", step_canary, False),
    ("regression", step_regression, False),
    ("watch", step_watch, False),  # before verify, which needs to know which issues are closed
    ("verify", step_verify, False),
    ("retire", step_retire, False),
    ("requeue", step_requeue, False),
    ("prune", step_prune, False),
    ("index", step_index, False),
]


def summary_text(db: DB, summary: dict) -> str:
    """A few lines for the nightly report: the last day's visits and candidates, and what each step found."""
    day = db.one(
        "SELECT COUNT(*) AS visits, COUNT(DISTINCT site) AS sites FROM own_visits"
        " WHERE started >= strftime('%Y-%m-%d %H:%M:%S', 'now', 'localtime', '-1 day')"
    )
    new = db.one(
        "SELECT COUNT(*) AS n FROM candidates"
        " WHERE first_seen >= strftime('%Y-%m-%d %H:%M:%S', 'now', 'localtime', '-1 day')"
    )
    lines = [f"Last 24 h: {day['visits']} visits, {day['sites']} sites, {new['n']} new candidates."]
    build = summary.get("build") or {}
    if build.get("commit"):
        lines.append(f"Build: {str(build['commit'])[:12]} {build.get('date', '')}".rstrip())
    canary = summary.get("canary") or {}
    if "pages" in canary:
        lines.append(f"Canary: {canary['pages'] - len(canary.get('failed') or {})} of {canary['pages']} pages OK")
    for step in ("regression", "verify", "watch", "retire", "requeue", "prune"):
        result = summary.get(step)
        if isinstance(result, dict):
            short = {k: (len(v) if isinstance(v, (list, dict)) else v) for k, v in result.items() if k != "seconds"}
            lines.append(f"{step}: " + ", ".join(f"{k} {v}" for k, v in short.items() if k != "traceback")[:200])
    if summary.get("failed_steps"):
        lines.append("Failed: " + ", ".join(summary["failed_steps"]))
    return "\n".join(lines)


def run(config: dict, only: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    db = DB.open(config)
    s = _settings(config)
    # The chain uses the same browsers as the workers: ask them to stop, and wait for running visits to finish
    from pathlib import Path

    stop_file = Path(config["data_dir"]) / "stop-workers"
    created = not stop_file.exists()
    stop_file.touch()
    deadline = time.time() + 600
    while time.time() < deadline and db.one("SELECT 1 FROM sites WHERE status = 'visiting' LIMIT 1"):
        time.sleep(10)
    time.sleep(35)  # a worker checks the stop file between visits and then closes its sessions
    try:
        return _run_steps(config, db, s, only)
    finally:
        if created:
            stop_file.unlink(missing_ok=True)


def _run_steps(config: dict, db: DB, s: dict, only: list[str] | None) -> int:
    run_id = db.start_run("nightly")
    summary: dict = {}
    failed = []
    for name, fn, fatal in STEPS:
        if only and name not in only:
            continue
        t0 = time.time()
        try:
            summary[name] = fn(config, db, s)
            log.info("%s: %s", name, json.dumps(summary[name], ensure_ascii=False)[:300])
        except Exception as exc:
            failed.append(name)
            summary[name] = {"error": str(exc)[:500], "traceback": traceback.format_exc()[-1500:]}
            log.error("%s failed: %s", name, exc)
            if fatal:
                break
        summary[name]["seconds"] = round(time.time() - t0, 1) if isinstance(summary[name], dict) else None
    status = "ok" if not failed else "failed"
    summary["failed_steps"] = failed
    db.finish_run(run_id, status, summary)
    print(f"nightly: {status}" + (f" ({', '.join(failed)})" if failed else ""))
    from webparity import alerts

    alerts.send_text(config, f"webparity nightly: {status}", summary_text(db, summary), -1 if status == "ok" else 0)
    return 0 if status == "ok" else 1
