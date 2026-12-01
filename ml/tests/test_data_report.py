"""생성 결과 점검(data_report.py)의 순수 로직 시험. torch·토크나이저 없이 돈다.

.venv/Scripts/python.exe -m pytest ml/tests/test_data_report.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # ml/

import data_report as dr  # noqa: E402
from judges import LABELS  # noqa: E402


def row(pair_id, original, *, split="train", template="t1", rewritten="고친 문장"):
    return {
        "pair_id": pair_id,
        "group_id": pair_id.rsplit("-", 1)[0],
        "original": original,
        "rewritten": rewritten,
        "labels": dict.fromkeys(LABELS, False),
        "corruption": None,
        "meta": {"template_id": template, "hard": None},
        "split": split,
    }


def test_trigrams_ignore_spacing():
    assert dr.trigrams("내일 3시까지") == dr.trigrams("내일3시 까지")
    assert dr.trigrams("네") == frozenset({"네"}) and dr.trigrams("  ") == frozenset()


def test_jaccard():
    a, b = dr.trigrams("내일 오전까지 보내드릴게요"), dr.trigrams("내일 오전까지 보내드릴게요")
    assert dr.jaccard(a, b) == 1.0
    assert dr.jaccard(a, dr.trigrams("주말에 영화 보러 갈래")) == 0.0
    assert dr.jaccard(a, frozenset()) == 0.0


def test_drafts_of_takes_one_line_per_group():
    rows = [row("g1-n0", "초안 하나"), row("g1-c1", "초안 하나"), row("g2-n0", "초안 둘")]
    assert [d["group_id"] for d in dr.drafts_of(rows)] == ["g1", "g2"]


def test_near_duplicates_compare_only_within_a_template():
    drafts = dr.drafts_of(
        [
            row("g1-n0", "내일 오전까지 자료 정리해서 보내드릴게요"),
            row("g2-n0", "내일 오전까지 자료 정리해서 보내드리겠습니다"),
            row("g3-n0", "내일 오전까지 자료 정리해서 보내드릴게요", template="t2"),  # 다른 틀: 견주지 않는다
            row("g4-n0", "주말에 같이 영화 보러 갈래?"),
        ]
    )
    found = dr.near_duplicates(drafts, 0.6)
    assert [(f["a"], f["b"]) for f in found] == [("g1", "g2")]
    assert 0.6 <= found[0]["similarity"] < 1.0
    assert dr.near_duplicates(drafts, 0.99) == []


def test_duplicate_summary_counts_drafts_per_split():
    rows = [
        row("g1-n0", "내일 오전까지 자료 정리해서 보내드릴게요", split="test"),
        row("g2-n0", "내일 오전까지 자료 정리해서 보내드릴게요!", split="test"),
        row("g3-n0", "주말에 같이 영화 보러 갈래?", split="test"),
        row("g4-n0", "회의는 다음 주 화요일로 미뤄졌어요", template="t2"),
    ]
    drafts = dr.drafts_of(rows)
    got = dr.duplicate_summary(drafts, dr.near_duplicates(drafts, 0.6))
    assert got["pairs"] == 1 and got["pairs_by_template"] == {"t1": 1}
    assert got["drafts_involved_by_split"] == {
        "test": {"involved": 2, "total": 3},
        "train": {"involved": 0, "total": 1},
    }


def test_quantiles_use_nearest_rank():
    assert dr.quantiles(list(range(1, 101))) == {"min": 1, "p50": 50, "p90": 90, "p99": 99, "max": 100}
    assert dr.quantiles([7]) == {"min": 7, "p50": 7, "p90": 7, "p99": 7, "max": 7}
    assert dr.quantiles([]) == {}


def test_length_summary_lists_pairs_over_the_limit():
    got = dr.length_summary([10, 300, 256, 257], ["a", "b", "c", "d"], 256)
    assert (got["over_max"], got["over_max_ids"], got["max"]) == (2, ["b", "d"], 300)


def test_main_writes_a_report_without_a_tokenizer(tmp_path, capsys):
    rows = [
        row("g1-n0", "내일 오전까지 자료 정리해서 보내드릴게요"),
        row("g2-n0", "내일 오전까지 자료 정리해서 보내드릴게요~"),
    ]
    data = tmp_path / "pairs.jsonl"
    data.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    assert dr.main(["--data", str(data)]) == 0
    capsys.readouterr()
    report = json.loads((tmp_path / "pairs.report.json").read_text(encoding="utf-8"))
    assert report["data"]["drafts"] == 2 and report["token_length"] is None
    assert report["similar_drafts"]["pairs"] == 1
    assert report["similar_drafts"]["examples"][0]["a_text"] == rows[0]["original"]


@pytest.mark.parametrize("threshold", [0.6, 0.9])
def test_identical_drafts_are_always_found(threshold):
    drafts = dr.drafts_of([row("g1-n0", "같은 초안입니다"), row("g2-n0", "같은 초안입니다")])
    assert dr.near_duplicates(drafts, threshold)[0]["similarity"] == 1.0
