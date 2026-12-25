import asyncio

import httpx
import pytest

from app.genie.evaluate import checkpoint, limited, remaining, restore
from app.genie.intent import IntentError, extract


def rejection(i):
    return dict(id=i, outcome="fail", status="blocked", violations=[], total=0,
                message="Groq HTTP 429. Rate limited. Try again later.", tools=[],
                tool_calls=0, cost_usd=None, latency_ms=20)


def test_old_report_keeps_ordinary_failures():
    target, current, history = restore({"grading_version": 2, "cases": [
        rejection(1) | dict(message="No matching dish"),
        rejection(2) | dict(outcome="unverified"), rejection(3)]})
    assert remaining(target, current) == [3]
    history.append(current[3])
    current[3] = dict(id=3, outcome="pass", violations=[], cost_usd=0.01,
                      latency_ms=14, tool_calls=3)
    report = checkpoint(target, current, history, "original.json")
    assert report["complete"]
    assert report["summary"]["samples"] == 3
    assert report["all_attempts_summary"]["samples"] == 4
    assert report["summary"]["outcomes"] == {"fail": 1, "unverified": 1, "pass": 1}
    assert remaining(*restore(report)[:2]) == []


def test_interrupted_run_and_no_replay_after_tool():
    row = rejection(1) | dict(tool_calls=1, tools=["add_to_cart"])
    assert not limited(row)
    assert not limited(rejection(2) | dict(violations=["diet"]))
    assert remaining([1, 2, 3], {1: row, 2: rejection(2)}) == [2, 3]
    with pytest.raises(ValueError):
        restore({"grading_version": 2, "cases": [row, row]})


def test_wait_hint(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "test")
    transport = httpx.MockTransport(lambda _: httpx.Response(429, headers={"Retry-After": "390"}))
    with pytest.raises(IntentError, match="Retry after 390 seconds"):
        asyncio.run(extract("lunch", transport=transport))


def test_previous_grading_version_cannot_be_mixed():
    with pytest.raises(ValueError, match="grading version"):
        restore({"cases": [rejection(1)]})
