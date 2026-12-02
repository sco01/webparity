import json
from types import SimpleNamespace

from webparity import nightly


class FakeDb:
    def __init__(self, before):
        self.summary = json.dumps({"regression": {"signatures": before}})

    def one(self, sql):
        return {"summary": self.summary}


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
