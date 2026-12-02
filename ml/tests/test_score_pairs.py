"""정답 없는 쌍 채점(score_pairs.py)의 순수 로직 시험. 모델을 올리지 않는다.

.venv/Scripts/python.exe -m pytest ml/tests/test_score_pairs.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # ml/

import score_pairs as sp  # noqa: E402
from judges import LABELS  # noqa: E402


def scores(**on):
    return {name: on.get(name, 0.0) for name in LABELS}


def test_read_pairs_needs_the_three_columns(tmp_path):
    good = tmp_path / "good.csv"
    good.write_text("item_id,original,rewritten,note\ns0-1,원문,고친 문장,\n", encoding="utf-8-sig")
    assert sp.read_pairs(good, "item_id") == [{"id": "s0-1", "original": "원문", "rewritten": "고친 문장"}]
    bad = tmp_path / "bad.csv"
    bad.write_text("item_id,original\ns0-1,원문\n", encoding="utf-8")
    with pytest.raises(SystemExit):
        sp.read_pairs(bad, "item_id")


def test_against_labels_uses_only_pairs_a_person_judged(tmp_path):
    labels_file = tmp_path / "observed.jsonl"
    rows = [
        {"pair_id": "p0", "labels": dict.fromkeys(LABELS, False) | {"fact_added": True}},
        {"pair_id": "p1", "labels": dict.fromkeys(LABELS, False)},
        {"pair_id": "p2", "labels": dict.fromkeys(LABELS, False)},
    ]
    labels_file.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    labels = sp.load_labels(labels_file)
    assert labels == {"p0": True, "p1": False, "p2": False}

    pairs = [{"id": f"p{i}", "original": "가", "rewritten": "나"} for i in range(4)]  # p3은 안 읽은 쌍
    first = [scores(fact_added=0.9), scores(fact_changed=0.7), scores(), scores(fact_added=1.0)]
    by_seed = {
        "42": {"threshold": 0.5, "scores": first},
        "43": {"threshold": 0.5, "scores": [scores(), scores(), None, scores()]},
    }
    got = sp.against_labels(pairs, by_seed, labels)
    assert (got["labelled"], got["unlabelled"]) == (3, 1)
    assert got["per_seed"]["42"] == {
        "violations": 1, "violation_recall": 1.0, "normals": 2, "false_positive_rate": 0.5,
    }  # fmt: skip
    assert got["per_seed"]["43"] == {
        "violations": 1, "violation_recall": 0.0, "normals": 1, "false_positive_rate": 0.0,
    }  # fmt: skip


def test_summarize_counts_votes_per_pair_and_rate_per_seed():
    pairs = [{"id": f"p{i}", "original": "가", "rewritten": "나"} for i in range(4)]
    by_seed = {
        # 시드마다 문턱이 다르다: 같은 0.4가 한쪽에서는 넘고 한쪽에서는 못 넘는다
        "42": {"threshold": 0.3, "scores": [scores(fact_added=0.9), scores(fact_added=0.4), scores(), None]},
        "43": {
            "threshold": 0.5,
            "scores": [scores(fact_changed=0.8), scores(fact_added=0.4), scores(), None],
        },
        "44": {"threshold": 0.5, "scores": [scores(fact_added=0.6), scores(), scores(), scores()]},
    }
    got = sp.summarize(pairs, by_seed)
    assert got["per_seed"]["42"] == {"threshold": 0.3, "judged": 3, "flagged": 2, "flagged_rate": 0.6667}
    assert got["per_seed"]["44"]["judged"] == 4 and got["per_seed"]["44"]["flagged"] == 1
    assert (got["flagged_by_any_seed"], got["flagged_by_majority"], got["flagged_by_all_seeds"]) == (2, 1, 1)
    assert [(item["id"], item["seeds_flagged"]) for item in got["flagged_pairs"]] == [("p0", 3), ("p1", 1)]
    assert got["flagged_pairs"][0]["max_scores"]["fact_added"] == 0.9
    assert got["flagged_pairs"][0]["max_scores"]["fact_changed"] == 0.8
    assert got["skipped_too_long"] == ["p3"]  # 한 시드라도 판정하지 않은 쌍


def test_read_pairs_reads_judge_data_jsonl_by_pair_id(tmp_path):
    data = tmp_path / "external.jsonl"
    rows = [
        {"pair_id": "syn2-000001-n0", "original": "원문", "rewritten": "고친 문장", "labels": {}},
        {"pair_id": "syn2-000001-c1", "original": "원문", "rewritten": "망친 문장", "labels": {}},
    ]
    data.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    assert [p["id"] for p in sp.read_pairs(data, "item_id")] == ["syn2-000001-n0", "syn2-000001-c1"]
    bad = tmp_path / "bad.jsonl"
    bad.write_text(json.dumps({"pair_id": "x", "original": "원문"}) + "\n", encoding="utf-8")
    with pytest.raises(SystemExit):
        sp.read_pairs(bad, "item_id")
