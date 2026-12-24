# SPDX-License-Identifier: BSD-2-Clause
"""The worker: takes sites from the queue and visits them, one at a time, until stopped.

Every visit gets new sessions, so it starts without the cookies, storage and cache of earlier visits (see
``Session``; Chromium kept them until its session ended, Firefox and Ladybird for good, 2026-11-23). The worker
pauses during the quiet hours (the nightly build and regression watch get the CPU), while the load average is
above ``worker.max_load`` and while the recording proxy doesn't answer. A stop file (``<data>/stop-workers``) makes
every worker finish its visit and wait.
"""

from __future__ import annotations

import logging
import os
import signal
import socket
import time
from datetime import datetime
from pathlib import Path

from webparity.browsers import Handle
from webparity.db import DB
from webparity.discover import Discoverer
from webparity.proxy import Proxy, ProxyError

log = logging.getLogger("webparity.worker")
RECYCLE_AFTER = 1  # visits per set of sessions


def in_quiet_hours(config: dict, now: datetime | None = None) -> bool:
    now = now or datetime.now()
    minute = now.hour * 60 + now.minute
    for span in config["worker"].get("quiet_hours") or []:
        start, end = (int(a) * 60 + int(b) for a, b in (part.split(":") for part in span.split("-")))
        if (start <= minute < end) if start <= end else (minute >= start or minute < end):
            return True
    return False


def overloaded(config: dict) -> bool:
    try:
        return os.getloadavg()[0] > float(config["worker"]["max_load"])
    except OSError:
        return False


class BrowserStartError(RuntimeError):
    pass


class Browsers:
    """The worker's browser handles, started lazily and replaced when broken.

    Ladybird's WebDriver allows one session at a time, so a session left behind by a worker that was killed blocks
    every new one. The session ids are kept in ``<data>/run/sessions-<worker>.json`` and ended at the next start.
    """

    def __init__(self, config: dict, proxy: Proxy | None, worker: str = "worker"):
        self.config, self.proxy = config, proxy
        self.handles: dict[str, Handle] = {}
        self.visits = 0
        self.session_file = Path(config["data_dir"]) / "run" / f"sessions-{worker}.json"
        self.end_left_over()

    def end_left_over(self) -> None:
        import json

        from webparity.bidi import end_ladybird_session, webdriver

        try:
            left = json.loads(self.session_file.read_text())
        except (OSError, ValueError):
            return
        for name, (base, session_id) in left.items():
            try:
                if name == "ladybird":
                    end_ladybird_session(base, session_id, timeout=30)
                else:
                    webdriver(base, "DELETE", f"/session/{session_id}", timeout=30)
                log.info("ended a %s session left behind (%s)", name, session_id)
            except Exception:
                pass
        self.session_file.unlink(missing_ok=True)

    def _save_sessions(self) -> None:
        import json

        sessions = {n: list(h.session.classic) for n, h in self.handles.items() if h.session and h.session.classic}
        self.session_file.parent.mkdir(parents=True, exist_ok=True)
        self.session_file.write_text(json.dumps(sessions))

    def get(self) -> dict[str, Handle]:
        if self.visits >= RECYCLE_AFTER:
            self.stop()
        for name in self.config["browsers"]:
            h = self.handles.get(name)
            if h is not None and h.alive():
                continue
            if h is not None:
                h.stop()
            proxy = self.proxy.chromium_settings() if (self.proxy and name == "chromium") else None
            h = Handle(name, self.config["endpoints"][name], proxy=proxy)
            for attempt in range(3):
                try:
                    h.start()
                    break
                except Exception as exc:
                    log.warning("starting %s failed (%s), attempt %d", name, exc, attempt + 1)
                    time.sleep(5 * (attempt + 1))
            else:
                raise BrowserStartError(f"{name} would not start")
            self.handles[name] = h
            self._save_sessions()
        return self.handles

    def after_visit(self, bundle) -> None:
        self.visits += 1
        # A crashed Ladybird or a failed step leaves a session in an unknown state: start fresh next time
        for name in list(self.handles):
            if not self.handles[name].alive() or (bundle.data.get("alive") or {}).get(name) is False:
                self.handles.pop(name).stop()

    def stop(self) -> None:
        for h in self.handles.values():
            h.stop()
        self.handles, self.visits = {}, 0
        self.session_file.unlink(missing_ok=True)


# Hosts that answer from anywhere: if none of them resolves and accepts a connection, the network is down
NETWORK_CHECK = ("www.wikipedia.org", "www.cloudflare.com", "www.google.com")


def network_up(hosts=NETWORK_CHECK, timeout: float = 5.0) -> bool:
    for host in hosts:
        try:
            with socket.create_connection((host, 443), timeout=timeout):
                return True
        except OSError:
            continue
    return False


def run(config: dict, once: bool = False, worker_name: str | None = None) -> int:
    from webparity import visit as visit_mod
    from webparity.detectors import page_unreached, server_refused, upstream_errors
    from webparity.known import Known

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    worker_name = worker_name or os.environ.get("WEBPARITY_WORKER") or socket.gethostname()
    db = DB.open(config)
    proxy = Proxy(config) if config["proxy"]["record"] else None
    browsers = Browsers(config, proxy, worker_name)
    stop_file = Path(config["data_dir"]) / "stop-workers"
    stopping = False

    def on_signal(*_):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)
    known, known_loaded = None, 0.0
    discoverer = Discoverer(db, config)
    visits = 0
    proxy_down = False
    while not stopping:
        if stop_file.exists() or in_quiet_hours(config) or overloaded(config):
            browsers.stop()
            if once:
                return 0
            time.sleep(30)
            continue
        if proxy is not None and not proxy.reachable():
            # Without the proxy every page fails at once: wait instead of using up the queue (2026-12-06: 17,600 empty
            # visits from two workers whose proxies were in a dead network namespace)
            if not proxy_down:
                log.error("the proxy at %s doesn't answer; no visits until it does", proxy.address)
                proxy_down = True
            browsers.stop()
            if once:
                return 1
            time.sleep(60)
            continue
        if proxy_down:
            log.info("the proxy answers again")
            proxy_down = False
        db.release_stale()
        site = db.claim(worker_name, exclude=config["worker"].get("exclude"))
        if site is None:
            if once:
                return 0
            time.sleep(30)
            continue
        if known is None or time.time() - known_loaded > 300:
            known, known_loaded = Known.from_config(config, db), time.time()
        started = time.time()
        try:
            handles = browsers.get()
            bundle = visit_mod.visit(site["url"], config, handles, proxy=proxy, known=known)
            browsers.after_visit(bundle)
            if proxy is not None and not bundle.data.get("recorded"):
                # The proxy went away after the check above: like a network outage, not the site's fault
                log.error("%s: the proxy couldn't record (%s); waiting", site["domain"], bundle.data.get("proxy_error"))
                browsers.stop()
                db.x(
                    "UPDATE sites SET status = 'queued', worker = NULL, attempts = MAX(0, attempts - 1) WHERE id = ?",
                    (site["id"],),
                )
                time.sleep(60)
                continue
            unreached = page_unreached(bundle)
            if unreached:
                if not network_up():
                    # Our own network is down, not the site: nothing is recorded, the claim goes back without using up
                    # an attempt, and the worker waits
                    log.error("%s: page not reached (%s) and the network is down; waiting", site["domain"], unreached)
                    browsers.stop()
                    db.x(
                        "UPDATE sites SET status = 'queued', worker = NULL, attempts = MAX(0, attempts - 1)"
                        " WHERE id = ?",
                        (site["id"],),
                    )
                    time.sleep(300)
                    continue
                # The site itself is unreachable: like a failed visit, tried again in six hours, dead after three
                db.record_visit(site["id"], bundle, worker_name, "unreached", time.time() - started)
                if site["attempts"] >= 3:
                    db.finish_site(site["id"], "failed", bundle.id)
                else:
                    db.finish_site(site["id"], "queued", bundle.id)
                    db.rest(site["id"], 6)
                log.info("%s: page not reached (%s)", site["domain"], unreached)
                visits += 1
                if once:
                    break
                continue
            lb = bundle.data["browsers"].get("ladybird", {})
            status_text = "partial" if any(isinstance(v, dict) and v.get("error") for v in lb.values()) else "ok"
            db.record_visit(site["id"], bundle, worker_name, status_text, time.time() - started)
            errors = [
                f["signature"] for f in bundle.data["findings"] if f["category"] == "error" and not f.get("known")
            ]
            blocked = any(bundle.m(n, "probe", "blocked") for n in bundle.data["browsers"] if n != "ladybird")
            status = "candidate" if errors else ("blocked" if blocked else "clean")
            refused = server_refused(bundle)
            if (refused or upstream_errors(bundle)) and site["attempts"] < 3:
                # The proxy lost responses (see detectors.proxy_errors): measure again rather than trust this visit -
                # but not at once: a server that refused connections is limiting us (2026-11-23), so it and every
                # site on it rest for six hours; other lost responses wait half an hour
                db.finish_site(site["id"], "queued", bundle.id)
                n = db.rest(site["id"], 6 if refused else 0.5)
                log.info("%s: %s, queued again later (%d sites)", site["domain"], "refused" if refused else "lost", n)
                status = "queued"
            else:
                db.finish_site(site["id"], status, bundle.id)
            if status != "blocked":
                try:
                    found = discoverer.visit(bundle.data)
                    if found["domains"] or found["subpages"]:
                        log.info("%s: %d new sites, %d sub pages", site["domain"], found["domains"], found["subpages"])
                except Exception as exc:  # finding new sites must never stop the visits
                    log.warning("%s: finding new sites failed: %s", site["domain"], exc)
            log.info("%s %.0f s %s", site["domain"], time.time() - started, ", ".join(errors[:4]) or "clean")
        except BrowserStartError as exc:
            # Not the site's fault: give the claim back without using up an attempt, and wait
            log.error("%s: %s; waiting", site["domain"], exc)
            browsers.stop()
            db.x(
                "UPDATE sites SET status = 'queued', worker = NULL, attempts = MAX(0, attempts - 1) WHERE id = ?",
                (site["id"],),
            )
            time.sleep(120)
            continue
        except (ProxyError, RuntimeError, OSError) as exc:
            log.error("%s failed: %s", site["domain"], exc)
            browsers.stop()
            db.finish_site(site["id"], "failed" if site["attempts"] >= 3 else "queued", None)
            time.sleep(10)
        visits += 1
        if once:
            break
    browsers.stop()
    return 0
