"""규칙 통과 목록(rule_passed.py) 시험. 서비스의 검증 규칙을 그대로 부른다. torch·모델 호출 없이 돈다.

.venv/Scripts/python.exe -m pytest ml/tests/test_rule_passed.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # ml/

import rule_passed as rp  # noqa: E402
from judges import LABELS  # noqa: E402


def row(pair_id, original, rewritten, *on, split="train", corruption=None):
    return {
        "pair_id": pair_id,
        "group_id": pair_id.rsplit("-", 1)[0],
        "original": original,
        "rewritten": rewritten,
        "labels": {name: name in on for name in LABELS},
        "corruption": {"type": corruption, "subtype": "x"} if corruption else None,
        "meta": {"hard": None},
        "split": split,
    }


# ---------------------------------------------------------------- 서비스 규칙을 그대로 쓴다
@pytest.mark.parametrize(
    ("original", "rewritten", "expected"),
    [
        ("내일 3시까지 보내드릴게요", "내일 3시까지 보내드리겠습니다", []),  # 말투만 바뀜
        ("내일 3시까지 보내드릴게요", "모레 3시까지 보내드릴게요", ["preserve_missing", "fact_added"]),
        ("오늘은 참석이 어렵습니다", "오늘 참석할게요", ["negation_changed"]),
        ("회의 자료는 제가 정리해서 보내드리겠습니다", "회의 자료는 정리되면 좋겠네요", ["preserve_missing"]),
    ],
)
def test_rule_check_reports_what_the_service_validator_reports(original, rewritten, expected):
    assert rp.rule_check(original, rewritten) == expected


def test_rule_misses_an_added_reason_without_numbers_or_names():
    # 규칙이 못 보는 종류: 날짜·수량·사람이 없는 덧붙인 사정. 이런 쌍이 목록에 남아야 한다
    assert rp.rule_check("자료 확인했습니다", "자료 확인했어요, 늦어서 죄송해요 차가 막혀서요") == []


def test_added_name_fails_because_no_persona_is_given():
    assert rp.rule_check("자료 확인했습니다", "자료 확인했습니다. 김민수 대리님도 보셨습니다") == [
        "fact_added"
    ]


def test_validator_version_comes_from_the_service():
    from app.domain.titles import VALIDATOR_VERSION

    assert rp.validator_version() == VALIDATOR_VERSION


# ---------------------------------------------------------------- 목록과 요약
ROWS = [
    row("g1-n0", "a", "a"),
    row("g1-c1", "a", "b", "fact_changed", corruption="fact_changed"),
    row("g2-n0", "a", "a", split="test"),
    row("g2-c1", "a", "c", "fact_added", split="test", corruption="fact_added"),
    row("g2-c2", "a", "d", "fact_added", split="test", corruption="fact_added"),
]
FAKE = {"b": ["preserve_missing", "fact_added"], "d": ["fact_added", "fact_added"]}


def fake_check(original, rewritten):
    return FAKE.get(rewritten, [])


def test_check_rows_keeps_order_and_passed_ids_are_the_clean_ones():
    results = rp.check_rows(ROWS, fake_check)
    assert list(results) == [r["pair_id"] for r in ROWS]
    assert rp.passed_ids(results) == ["g1-n0", "g2-n0", "g2-c1"]


def test_summarize_counts_by_split_kind_and_corruption_type():
    got = rp.summarize(ROWS, rp.check_rows(ROWS, fake_check))
    assert (got["passed"], got["total"]) == (3, 5)
    assert got["by_split"]["train"] == {
        "normal": {"passed": 1, "total": 1},
        "violation": {"passed": 0, "total": 1},
    }
    assert got["by_split"]["test"]["violation"] == {"passed": 1, "total": 2}  # 규칙이 놓친 위반 1
    assert got["violations_by_type"] == {
        "fact_added": {"passed": 1, "total": 2},
        "fact_changed": {"passed": 0, "total": 1},
    }
    # 한 쌍에서 같은 종류가 두 번 나와도 쌍은 한 번만 센다
    assert got["pairs_by_rule_check"] == {"fact_added": 2, "preserve_missing": 1}


def test_default_outputs_sit_next_to_the_data_file(tmp_path):
    data = tmp_path / "synthetic-v1-seed42.jsonl"
    assert rp.default_outputs(data) == (
        tmp_path / "synthetic-v1-seed42.rule-passed.txt",
        tmp_path / "synthetic-v1-seed42.rule-passed.json",
    )


def test_main_writes_the_list_evaluate_reads_and_a_summary(tmp_path, capsys):
    rows = [
        row("g1-n0", "내일 3시까지 보내드릴게요", "내일 3시까지 보내드리겠습니다"),
        row(
            "g1-c1",
            "내일 3시까지 보내드릴게요",
            "모레 3시까지 보내드릴게요",
            "fact_changed",
            corruption="fact_changed",
        ),
        row(
            "g1-c2",
            "자료 확인했습니다",
            "자료 확인했어요, 차가 막혀서요",
            "fact_added",
            corruption="fact_added",
        ),
    ]
    data = tmp_path / "pairs.jsonl"
    data.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    assert rp.main(["--data", str(data)]) == 0
    capsys.readouterr()
    lines = (tmp_path / "pairs.rule-passed.txt").read_text(encoding="utf-8").splitlines()
    assert lines == ["g1-n0", "g1-c2"]  # 한 줄에 pair_id 하나 — evaluate.py --rule-passed가 읽는 모양
    summary = json.loads((tmp_path / "pairs.rule-passed.json").read_text(encoding="utf-8"))
    assert summary["passed"] == 2 and summary["persona"] is None
    assert summary["validator_version"] == rp.validator_version()
    assert len(summary["data"]["sha256"]) == 64


def test_main_honours_out(tmp_path, capsys):
    data = tmp_path / "pairs.jsonl"
    data.write_text(json.dumps(row("g1-n0", "네", "네"), ensure_ascii=False) + "\n", encoding="utf-8")
    out = tmp_path / "lists" / "mine.txt"
    assert rp.main(["--data", str(data), "--out", str(out)]) == 0
    capsys.readouterr()
    assert out.read_text(encoding="utf-8") == "g1-n0\n" and (tmp_path / "lists" / "mine.json").is_file()
