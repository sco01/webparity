# SPDX-License-Identifier: BSD-2-Clause
import json
from types import SimpleNamespace

from webparity import nightly


class FakeDb:
    def __init__(self, *runs):
        self.rows = [{"summary": json.dumps({"regression": {"signatures": run}})} for run in runs]

    def q(self, sql, args=()):
        return self.rows[: args[0]]


def bundle(url, sigs, unreached=False):
    errors = [{"url": url, "method": "GET", "user_agent": "Chrome", "error": "502"}] if unreached else []
    findings = [{"signature": s, "category": "error"} for s in sigs]
    return SimpleNamespace(data={"url": url, "findings": findings, "proxy_upstream_errors": errors})


def test_unreached_site_keeps_previous_signatures(monkeypatch):
    a, b = "https://a.example/", "https://b.example/page"
    visits = [(a, bundle(a, [], unreached=True)), (b, bundle(b, ["layout:x", "layout:y"]))]
    monkeypatch.setattr(nightly, "_visit_list", lambda config, entries, deep: iter(visits))
    result = nightly.step_regression({}, FakeDb({a: ["layout:a"], b: ["layout:x"]}), {"regression_sites": [a, b]})
    assert result["unreached"] == {a: "502"}
    assert result["signatures"][a] == ["layout:a"]
    assert result["new"] == {b: ["layout:y"]}


def test_signature_seen_on_an_earlier_night_is_not_new(monkeypatch):
    a = "https://a.example/"
    visits = [(a, bundle(a, ["image-differs", "layout:x"]))]
    monkeypatch.setattr(nightly, "_visit_list", lambda config, entries, deep: iter(visits))
    db = FakeDb({a: []}, {a: ["image-differs"]}, {a: []})
    result = nightly.step_regression({}, db, {"regression_sites": [a]})
    assert result["new"] == {a: ["layout:x"]}


def test_site_without_history_reports_nothing_new(monkeypatch):
    a = "https://a.example/"
    monkeypatch.setattr(nightly, "_visit_list", lambda config, entries, deep: iter([(a, bundle(a, ["layout:x"]))]))
    assert nightly.step_regression({}, FakeDb(), {"regression_sites": [a]})["new"] == {}
