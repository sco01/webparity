# SPDX-License-Identifier: BSD-2-Clause
"""The database: SQLite in WAL mode, shared by the workers, the web interface and the CLI.

Schema changes are migrations, applied in order and recorded in ``meta.schema_version``. Never edit an applied
migration; add a new one.

Sites are the queue: ``status`` is ``queued``, ``visiting`` (claimed by a worker), ``clean`` (no error findings; not
visited again unless requeued), ``candidate`` (has error findings), ``blocked`` (a bot wall in the reference),
``failed`` (tried again up to three times), ``dead`` or ``retired``.
A site is taken by priority, then by id; ``recheck`` marks a site queued again because of a candidate or a fix.
"""

from __future__ import annotations

import ipaddress
import json
import socket
import sqlite3
import time
from collections.abc import Iterable
from pathlib import Path
from typing import Any

MIGRATIONS: list[str] = [
    # 1: the core tables
    """
    CREATE TABLE sites (
        id INTEGER PRIMARY KEY,
        url TEXT NOT NULL,
        domain TEXT NOT NULL UNIQUE,
        source TEXT,
        priority INTEGER NOT NULL DEFAULT 50,
        status TEXT NOT NULL DEFAULT 'queued',
        added TEXT,
        visited TEXT,
        attempts INTEGER NOT NULL DEFAULT 0,
        worker TEXT,
        claimed_at TEXT,
        recheck INTEGER NOT NULL DEFAULT 0,
        last_visit TEXT,
        template TEXT,
        note TEXT
    );
    CREATE INDEX sites_queue ON sites(status, priority DESC, id);

    CREATE TABLE visits (
        id TEXT PRIMARY KEY,
        site INTEGER NOT NULL,
        url TEXT NOT NULL,
        started TEXT NOT NULL,
        seconds REAL,
        worker TEXT,
        build TEXT,
        browsers TEXT,
        status TEXT,
        errors INTEGER NOT NULL DEFAULT 0,
        infos INTEGER NOT NULL DEFAULT 0,
        first_error TEXT,
        path TEXT,
        recording INTEGER NOT NULL DEFAULT 0,
        source TEXT NOT NULL DEFAULT 'webparity'
    );
    CREATE INDEX visits_site ON visits(site);
    CREATE INDEX visits_started ON visits(started);

    CREATE TABLE findings (
        id INTEGER PRIMARY KEY,
        visit TEXT NOT NULL,
        site INTEGER NOT NULL,
        signature TEXT NOT NULL,
        category TEXT NOT NULL,
        detector TEXT,
        text TEXT,
        data TEXT,
        known TEXT
    );
    CREATE INDEX findings_signature ON findings(signature);
    CREATE INDEX findings_visit ON findings(visit);
    CREATE INDEX findings_site ON findings(site);

    -- One row per error signature: the work list. status: new, investigating, filed, known, dismissed, fixed
    CREATE TABLE candidates (
        signature TEXT PRIMARY KEY,
        text TEXT,
        first_seen TEXT,
        last_seen TEXT,
        sites INTEGER NOT NULL DEFAULT 0,
        status TEXT NOT NULL DEFAULT 'new',
        issue TEXT,
        note TEXT
    );

    -- Features Ladybird reports as missing (FIXME / not implemented), counted by site
    CREATE TABLE missing_features (
        signature TEXT PRIMARY KEY,
        first_seen TEXT,
        last_seen TEXT,
        sites INTEGER NOT NULL DEFAULT 0
    );

    -- Per-site exceptions: this signature on this site is explained (site bug, bot wall, ...)
    CREATE TABLE site_exceptions (
        id INTEGER PRIMARY KEY,
        domain TEXT NOT NULL,
        signature TEXT NOT NULL,
        reason TEXT,
        added TEXT,
        UNIQUE(domain, signature)
    );

    -- Issues: drafts we wrote and issues filed upstream
    CREATE TABLE issues (
        id INTEGER PRIMARY KEY,
        number INTEGER UNIQUE,
        draft TEXT UNIQUE,
        title TEXT,
        kind TEXT NOT NULL DEFAULT 'issue',
        state TEXT NOT NULL DEFAULT 'draft',
        signatures TEXT,
        test_case TEXT,
        created TEXT,
        filed TEXT,
        closed TEXT,
        closed_by TEXT,
        last_checked TEXT,
        verified TEXT,
        verified_result TEXT,
        note TEXT
    );

    -- Nightly runs and other jobs, for the monitoring page and alerts
    CREATE TABLE runs (
        id INTEGER PRIMARY KEY,
        kind TEXT NOT NULL,
        started TEXT NOT NULL,
        finished TEXT,
        status TEXT,
        summary TEXT
    );
    CREATE INDEX runs_kind ON runs(kind, started);

    CREATE TABLE alerts (
        id INTEGER PRIMARY KEY,
        rule TEXT NOT NULL,
        started TEXT NOT NULL,
        resolved TEXT,
        message TEXT,
        notified TEXT
    );
    """,
    # 2: the issue a comment was posted on
    """
    ALTER TABLE issues ADD COLUMN target INTEGER
    """,
    # 3: webparity's own visits, without the previous explorer's imported ones (for monitoring)
    """
    CREATE VIEW own_visits AS SELECT * FROM visits WHERE source = 'webparity'
    """,
    # 4: the review page's edits of a draft's form fields (JSON), and its "filed as #N" mark (JSON)
    """
    ALTER TABLE issues ADD COLUMN fields TEXT;
    ALTER TABLE issues ADD COLUMN review_mark TEXT;
    """,
    # 5: the server (IP address) a claimed site's host resolved to, so no two workers visit one server at a time
    """
    ALTER TABLE sites ADD COLUMN server TEXT
    """,
    # 6: a queued site is not taken before this time (a server that refused connections gets a rest)
    """
    ALTER TABLE sites ADD COLUMN not_before TEXT
    """,
    # 7: 0 when the nightly prune has deleted the visit's screenshots
    """
    ALTER TABLE visits ADD COLUMN screenshots INTEGER NOT NULL DEFAULT 1
    """,
]

# A site's host: its domain up to the first "/" (sub pages are sites of their own, "host/path")
_HOST = "substr({t}.domain, 1, instr({t}.domain || '/', '/') - 1)"


def server_of(host: str) -> str | None:
    """The first address the host resolves to, or None."""
    try:
        infos = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError):
        return None
    return infos[0][4][0] if infos else None


def now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


class DB:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.path), timeout=60, isolation_level=None, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA busy_timeout=60000")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.migrate()

    @classmethod
    def open(cls, config: dict) -> DB:
        return cls(Path(config["data_dir"]) / "webparity.db")

    # --- schema ---------------------------------------------------------------------------------------------------
    def migrate(self) -> int:
        self.conn.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")
        row = self.conn.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()
        version = int(row[0]) if row else 0
        for i, sql in enumerate(MIGRATIONS[version:], start=version + 1):
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                for statement in _split(sql):
                    self.conn.execute(statement)
                self.conn.execute("INSERT OR REPLACE INTO meta VALUES ('schema_version', ?)", (str(i),))
                self.conn.execute("COMMIT")
            except Exception:
                self.conn.execute("ROLLBACK")
                raise
        return len(MIGRATIONS)

    # --- helpers --------------------------------------------------------------------------------------------------
    def q(self, sql: str, args: Iterable[Any] = ()) -> list[sqlite3.Row]:
        return self.conn.execute(sql, tuple(args)).fetchall()

    def one(self, sql: str, args: Iterable[Any] = ()) -> sqlite3.Row | None:
        return self.conn.execute(sql, tuple(args)).fetchone()

    def x(self, sql: str, args: Iterable[Any] = ()) -> sqlite3.Cursor:
        return self.conn.execute(sql, tuple(args))

    def tx(self):
        return _Tx(self.conn)

    # --- sites and the queue --------------------------------------------------------------------------------------
    def add_site(self, url: str, source: str = "", priority: int = 50) -> bool:
        from webparity.sites import domain_of

        d = domain_of(url)
        if not d:
            return False
        cur = self.x(
            "INSERT OR IGNORE INTO sites (url, domain, source, priority, added) VALUES (?, ?, ?, ?, ?)",
            (url, d, source, priority, now()),
        )
        return cur.rowcount > 0

    def claim(self, worker: str | None = None, resolve=server_of, exclude: dict | None = None) -> sqlite3.Row | None:
        """Takes the next queued site for this worker, atomically.

        A site is skipped while another worker visits the same host (sub pages are sites of their own) or a host on the
        same server (2026-11-23: two workers visited two pages of one site at once, and of another site on the same
        server minutes later - about 400 connections in a few seconds each time, and the server's firewall blocked us).
        The server is resolved outside the transaction, so a slow DNS answer doesn't hold the database lock.
        ``exclude`` is ``worker.exclude`` from the configuration: a site on an excluded server or domain is retired.
        """
        worker = worker or socket.gethostname()
        networks = [ipaddress.ip_network(n, strict=False) for n in (exclude or {}).get("servers") or []]
        domains = [d.lower().strip(".") for d in (exclude or {}).get("domains") or []]
        host_v, host_s = _HOST.format(t="v"), _HOST.format(t="s")
        busy_host = f"EXISTS (SELECT 1 FROM sites v WHERE v.status = 'visiting' AND {host_v} = {host_s})"
        # The first site of each registrable domain (a site's sub pages and subdomains come one after another, and
        # subdomains are often on one server), at most 20; read on until there are 20 (one domain can fill the top of
        # the queue with thousands of sub pages)
        from webparity.sites import registrable

        seen: set[str] = set()
        candidates = []
        cursor = self.conn.execute(
            f"SELECT s.id, {host_s} AS host FROM sites s WHERE s.status = 'queued' AND NOT {busy_host}"
            " AND (s.not_before IS NULL OR s.not_before <= ?) ORDER BY s.priority DESC, s.id",
            (now(),),
        )
        for row in cursor:
            d = registrable(row["host"])
            if d not in seen:
                seen.add(d)
                candidates.append(row)
                if len(candidates) >= 20:
                    break
        cursor.close()
        for cand in candidates:
            host = cand["host"]
            reason = next((d for d in domains if host == d or host.endswith("." + d)), None)
            server = resolve(host) if resolve and reason is None else None
            if server and reason is None:
                address = ipaddress.ip_address(server)
                reason = next((str(n) for n in networks if address.version == n.version and address in n), None)
            if reason is not None:
                # Retired for good, with every queued page of the host (or, for a domain, of the domain)
                host_value = _HOST.format(t="sites")
                match, args = (
                    (f"{host_value} = ?", [host])
                    if reason not in domains
                    else (f"({host_value} = ? OR {host_value} LIKE ?)", [reason, "%." + reason])
                )
                self.x(
                    f"UPDATE sites SET status = 'retired', note = ? WHERE status = 'queued' AND {match}",
                    [f"excluded ({reason})", *args],
                )
                continue
            with self.tx():
                ok = self.one(
                    f"SELECT 1 FROM sites s WHERE s.id = ? AND s.status = 'queued' AND NOT {busy_host}"
                    " AND (? IS NULL OR NOT EXISTS"
                    " (SELECT 1 FROM sites v WHERE v.status = 'visiting' AND v.server = ?))",
                    (cand["id"], server, server),
                )
                if ok is None:
                    continue
                self.x(
                    "UPDATE sites SET status = 'visiting', worker = ?, claimed_at = ?, attempts = attempts + 1,"
                    " server = ? WHERE id = ?",
                    (worker, now(), server, cand["id"]),
                )
            return self.one("SELECT * FROM sites WHERE id = ?", (cand["id"],))
        return None

    def release_stale(self, minutes: int = 30) -> int:
        """Sites claimed by a worker that died go back to the queue."""
        cutoff = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - minutes * 60))
        return self.x(
            "UPDATE sites SET status = 'queued', worker = NULL WHERE status = 'visiting' AND claimed_at < ?", (cutoff,)
        ).rowcount

    def rest(self, site_id: int, hours: float) -> int:
        """Queues the site again, and with it every queued site on its server, not before ``hours`` from now."""
        until = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() + hours * 3600))
        row = self.one("SELECT server FROM sites WHERE id = ?", (site_id,))
        self.x("UPDATE sites SET status = 'queued', worker = NULL, not_before = ? WHERE id = ?", (until, site_id))
        if row is None or not row["server"]:
            return 1
        return (
            1
            + self.x(
                "UPDATE sites SET not_before = ? WHERE status = 'queued' AND server = ? AND id != ?",
                (until, row["server"], site_id),
            ).rowcount
        )

    def finish_site(self, site_id: int, status: str, visit_id: str | None) -> None:
        self.x(
            "UPDATE sites SET status = ?, visited = ?, last_visit = ?, worker = NULL, recheck = 0 WHERE id = ?",
            (status, now(), visit_id, site_id),
        )

    def requeue(self, where: str, args: Iterable[Any] = (), priority: int | None = None) -> int:
        sql = "UPDATE sites SET status = 'queued', recheck = 1" + (", priority = ?" if priority is not None else "")
        params = ([priority] if priority is not None else []) + list(args)
        return self.x(sql + f" WHERE status != 'retired' AND ({where})", params).rowcount

    # --- visits and findings --------------------------------------------------------------------------------------
    def record_visit(self, site_id: int, bundle, worker: str, status: str, seconds: float) -> None:
        findings = bundle.data.get("findings", [])
        errors = [f for f in findings if f["category"] == "error" and not f.get("known")]
        with self.tx():
            self.x(
                "INSERT OR REPLACE INTO visits (id, site, url, started, seconds, worker, build, browsers, status,"
                " errors,"
                " infos, first_error, path, recording) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    bundle.id,
                    site_id,
                    bundle.data["url"],
                    bundle.data.get("started") or now(),
                    round(seconds, 1),
                    worker,
                    (bundle.data.get("build") or {}).get("commit"),
                    ",".join(bundle.data.get("browsers", {})),
                    status,
                    len(errors),
                    sum(1 for f in findings if f["category"] == "info"),
                    errors[0]["signature"] if errors else None,
                    str(bundle.path),
                    int(bundle.has("recording.warc.gz")),
                ),
            )
            self.x("DELETE FROM findings WHERE visit = ?", (bundle.id,))
            for f in findings:
                self.x(
                    "INSERT INTO findings (visit, site, signature, category, detector, text, data, known)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        bundle.id,
                        site_id,
                        f["signature"],
                        f["category"],
                        f.get("detector"),
                        f.get("text"),
                        json.dumps(f.get("data") or {}, ensure_ascii=False),
                        f.get("known"),
                    ),
                )
            for f in findings:
                table = "candidates" if f["category"] == "error" and not f.get("known") else None
                if f["signature"].startswith("missing-feature:"):
                    table = "missing_features"
                if table is None:
                    continue
                sites = self.one(
                    "SELECT COUNT(DISTINCT site) FROM findings WHERE signature = ? AND category = ?",
                    (f["signature"], f["category"]),
                )[0]
                if table == "candidates":
                    # A candidate that was gone (no longer on any site) or fixed comes back as new, with a note: a
                    # finding that returns after its issue's fix is a regression, and one that was gone may be timing.
                    back = f"back {now()[:10]} (was "
                    self.x(
                        "INSERT INTO candidates (signature, text, first_seen, last_seen, sites) VALUES (?, ?, ?, ?, ?)"
                        " ON CONFLICT(signature) DO UPDATE SET last_seen = excluded.last_seen, sites = excluded.sites,"
                        " text = COALESCE(excluded.text, text),"
                        " note = CASE WHEN status IN ('gone', 'fixed')"
                        " THEN COALESCE(note || ' · ', '') || ? || status || ')' ELSE note END,"
                        " status = CASE WHEN status IN ('gone', 'fixed') THEN 'new' ELSE status END",
                        (f["signature"], f.get("text"), now(), now(), sites, back),
                    )
                else:
                    self.x(
                        "INSERT INTO missing_features (signature, first_seen, last_seen, sites) VALUES (?, ?, ?, ?)"
                        " ON CONFLICT(signature) DO UPDATE SET last_seen = excluded.last_seen, sites = excluded.sites",
                        (f["signature"], now(), now(), sites),
                    )

    def replace_findings(self, bundle) -> bool:
        """After a reanalysis: the visit's findings and its error counts from the bundle. Unlike record_visit, the
        candidate and missing-feature tables are left as they are (a finding a reanalysis no longer reports doesn't
        make a candidate gone, and an old signature must not come back as new). False when the visit isn't recorded
        (still running, or never imported)."""
        if not self.one("SELECT 1 FROM visits WHERE id = ?", (bundle.id,)):
            return False
        findings = bundle.data.get("findings", [])
        errors = [f for f in findings if f["category"] == "error" and not f.get("known")]
        with self.tx():
            site = self.one("SELECT site FROM visits WHERE id = ?", (bundle.id,))[0]
            self.x(
                "UPDATE visits SET errors = ?, infos = ?, first_error = ? WHERE id = ?",
                (
                    len(errors),
                    sum(1 for f in findings if f["category"] == "info"),
                    errors[0]["signature"] if errors else None,
                    bundle.id,
                ),
            )
            self.x("DELETE FROM findings WHERE visit = ?", (bundle.id,))
            for f in findings:
                self.x(
                    "INSERT INTO findings (visit, site, signature, category, detector, text, data, known)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        bundle.id,
                        site,
                        f["signature"],
                        f["category"],
                        f.get("detector"),
                        f.get("text"),
                        json.dumps(f.get("data") or {}, ensure_ascii=False),
                        f.get("known"),
                    ),
                )
        return True

    def site_exceptions(self, domain: str) -> dict[str, str]:
        return {
            r["signature"]: r["reason"] for r in self.q("SELECT * FROM site_exceptions WHERE domain = ?", (domain,))
        }

    # --- runs -----------------------------------------------------------------------------------------------------
    def start_run(self, kind: str) -> int:
        return self.x("INSERT INTO runs (kind, started, status) VALUES (?, ?, 'running')", (kind, now())).lastrowid

    def finish_run(self, run_id: int, status: str, summary: dict | str) -> None:
        if not isinstance(summary, str):
            summary = json.dumps(summary, ensure_ascii=False)
        self.x("UPDATE runs SET finished = ?, status = ?, summary = ? WHERE id = ?", (now(), status, summary, run_id))


class _Tx:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def __enter__(self):
        self.conn.execute("BEGIN IMMEDIATE")
        return self

    def __exit__(self, exc_type, exc, tb):
        self.conn.execute("COMMIT" if exc_type is None else "ROLLBACK")
        return False


def _split(sql: str) -> list[str]:
    """Splits a migration into statements (no semicolons inside our statements, comments are dropped)."""
    lines = [line for line in sql.splitlines() if not line.strip().startswith("--")]
    return [s.strip() for s in "\n".join(lines).split(";") if s.strip()]
