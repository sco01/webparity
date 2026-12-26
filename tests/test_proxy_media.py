# SPDX-License-Identifier: BSD-2-Clause
"""The proxy addon passes video and audio on as they arrive. mitmproxy and warcio are only in the proxy's image, so the
modules are stubbed and the recorder's writing is replaced."""

import importlib.util
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

ADDON = Path(__file__).parent.parent / "images/proxy/webparity_proxy.py"


@pytest.fixture
def addon(monkeypatch):
    stubs = {
        "mitmproxy": {"ctx": None, "http": SimpleNamespace(HTTPFlow=object)},
        "warcio": {},
        "warcio.archiveiterator": {"ArchiveIterator": None},
        "warcio.statusandheaders": {"StatusAndHeaders": None},
        "warcio.warcwriter": {"WARCWriter": None},
    }
    for name, attributes in stubs.items():
        module = ModuleType(name)
        module.__dict__.update(attributes)
        monkeypatch.setitem(sys.modules, name, module)
    spec = importlib.util.spec_from_file_location("webparity_proxy", ADDON)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    written = []
    monkeypatch.setattr(
        module.Recorder,
        "write_locked",
        lambda self, flow, body, truncated=False: written.append((flow.id, body, truncated)),
    )
    module.written = written
    return module


def _flow(id="a", **headers):
    response = SimpleNamespace(
        status_code=206, headers={k.replace("_", "-"): v for k, v in headers.items()}, raw_content=None, stream=False
    )
    return SimpleNamespace(id=id, response=response, metadata={})


@pytest.mark.parametrize(
    "status, headers, streamed",
    [
        (206, {"content-type": "video/mp4", "content-length": "27254467"}, True),
        (200, {"content-type": "Audio/MPEG"}, True),  # no length: a live stream may never end
        (200, {"content-type": "video/mp4", "content-length": "5000"}, False),
        (200, {"content-type": "text/html", "content-length": "27254467"}, False),
        (404, {"content-type": "video/mp4", "content-length": "27254467"}, False),
        (200, {}, False),
    ],
)
def test_only_large_media_is_streamed(addon, status, headers, streamed):
    assert addon._stream_media(status, headers) is streamed


def test_partial_range(addon):
    assert addon._partial_range("bytes 100-999/1000", 50) == "bytes 100-149/1000"
    assert addon._partial_range("bytes 0-999/*", 1) == "bytes 0-0/*"
    assert addon._partial_range("nonsense", 50) == "nonsense"


def test_streamed_media_is_recorded_once(addon):
    recorder, flow = addon.Recorder(), _flow()
    recorder.stream(flow)
    assert [flow.response.stream(d) for d in (b"ab", b"cd", b"")] == [b"ab", b"cd", b""]
    recorder.finish(flow)
    recorder.finish(flow)
    assert addon.written == [("a", b"abcd", False)]


def test_unfinished_media_is_recorded_when_the_recording_ends(addon):
    recorder, flow = addon.Recorder(), _flow()
    recorder.stream(flow)
    flow.response.stream(b"ab")
    recorder.set_pass()
    recorder.finish(flow, truncated=True)  # the browser closes the connection afterwards
    assert addon.written == [("a", b"ab", True)]


def test_other_responses_are_recorded_as_before(addon):
    recorder, flow = addon.Recorder(), _flow()
    flow.response.raw_content = b"body"
    recorder.finish(flow, truncated=True)  # an error
    recorder.finish(flow)
    assert addon.written == [("a", b"body", False)]


def test_replay_answers_the_requested_part(addon):
    def entry(first, body):
        headers = [("Content-Type", "video/mp4"), ("Content-Range", f"bytes {first}-{first + len(body) - 1}/100")]
        return {"status": 206, "headers": headers, "body": body}

    start, short, later = entry(0, b"x" * 10), entry(0, b"x" * 5), entry(50, b"y" * 20)
    entries = [short, start, later]
    assert addon._media_part("bytes=0-", entries) == (0, start, 0, 9, "100")
    assert addon._media_part("bytes=4-6", entries) == (4, start, 4, 6, "100")
    assert addon._media_part("bytes=60-", entries) == (60, later, 10, 19, "100")
    assert addon._media_part("bytes=10-", entries) == (10, None, 0, 0, "100")
    assert addon._media_part("", entries) is None
    page = {"status": 200, "headers": [("Content-Type", "text/html")], "body": b"hello"}
    assert addon._media_part("bytes=0-", [page]) is None
