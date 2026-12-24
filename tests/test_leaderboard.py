"""The public results page: nothing on it may be typed in by hand or guessed."""
import importlib.util
import json
from pathlib import Path

import pytest

from chaosllm.runner import CRASHED, GRACEFUL_FAIL, HUNG, NOT_TRIGGERED, RECOVERED, WRONG_OUTPUT
from chaosllm.scenarios import DEFAULT_SET, SCENARIOS

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("leaderboard", ROOT / "case-studies" / "leaderboard.py")
board = importlib.util.module_from_spec(spec)
spec.loader.exec_module(board)
DATA = json.loads((ROOT / "docs" / "site" / "leaderboard.json").read_text(encoding="utf-8"))
NEW = {"version": "2.0", "score": 80.0, "grade": "B", "results": [{"name": "hang"}]}


def test_every_framework_has_its_app_and_its_result():
    assert {f["key"] for f in DATA["frameworks"]} == set(board.FRAMEWORKS)
    for key in board.FRAMEWORKS:
        assert (ROOT / "case-studies" / "drivers" / "frameworks" / f"{key}_app.py").exists()


@pytest.mark.parametrize("f", DATA["frameworks"], ids=lambda f: f["key"])
def test_the_score_is_the_one_of_its_marks(f):
    assert [r["name"] for r in f["results"]] == list(DEFAULT_SET)
    assert all(r["title"] == SCENARIOS[r["name"]].title for r in f["results"])
    counted = [r for r in f["results"] if r["verdict"] != NOT_TRIGGERED]
    assert f["score"] == pytest.approx(100 * sum(r["points"] for r in counted) / len(counted), abs=0.06)
    assert f["history"][-1] == {"date": f["date"], "version": f["version"], "score": f["score"]}


def test_the_page_knows_a_mark_for_every_result():
    js = (ROOT / "docs" / "site" / "leaderboard.js").read_text(encoding="utf-8")
    assert all(f"{v}: [" in js for v in (RECOVERED, GRACEFUL_FAIL, WRONG_OUTPUT, HUNG, CRASHED, NOT_TRIGGERED))


def test_a_failed_test_keeps_the_last_real_result():
    old = board.merge({}, "agno", NEW, "", "2027-01-04")
    kept = board.merge(old, "agno", None, "could not be installed", "2027-01-11")
    assert kept["score"] == 80.0 and kept["date"] == "2027-01-04" and "2027-01-11: could not" in kept["problem"]
    assert "problem" not in board.merge(kept, "agno", NEW, "", "2027-01-18")


def test_history_keeps_changes_and_not_every_week():
    e = {}
    for i, (version, score) in enumerate([("1", 70), ("1", 70), ("1", 70), ("1", 70), ("2", 90), ("2", 90)]):
        e = board.merge(e, "agno", {**NEW, "version": version, "score": score}, "", f"2027-01-{i + 1:02d}")
    assert [(h["date"][-2:], h["score"]) for h in e["history"]] == [("01", 70), ("04", 70), ("05", 90), ("06", 90)]
    again = board.merge(e, "agno", {**NEW, "version": "2", "score": 85}, "", "2027-01-06")  # twice on one day
    assert [h["score"] for h in again["history"]] == [70, 70, 90, 85]
