"""0단계 집계: 일부만 채운 작은 시트로 세는 법과 JSONL 모양을 확인한다."""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "step0"))

import make_sheet  # noqa: E402
import tally  # noqa: E402


def key_row(item_id: str, condition: str, sheet: str = "main", prompt: str = "rewrite-v3") -> dict[str, str]:
    row = dict.fromkeys(make_sheet.KEY_COLUMNS, "")
    row.update(
        item_id=item_id,
        sheet=sheet,
        case_id="T1",
        relation="팀장",
        situation="거절",
        condition=condition,
        model_version="claude-test",
        prompt_version=prompt,
        rule_passed=str(sheet == "main"),
    )
    return row


def sheet_row(item_id: str, rewritten: str, **cells: str) -> dict[str, str]:
    row = dict.fromkeys(make_sheet.SHEET_COLUMNS, "")
    row.update(item_id=item_id, relation="팀장", original="오늘 못 가요", rewritten=rewritten)
    row.update(cells)
    return row


def make_fixture(tmp_path: Path) -> tuple[Path, Path]:
    sheet = [
        sheet_row("s0-normal", "오늘은 못 갑니다.", reviewer="kim"),  # 이름만 → 다 X
        sheet_row("s0-added", "몸이 안 좋아서 오늘 못 갑니다.", fact_added="O", reviewer="kim", note="사유"),
        sheet_row("s0-two", "내일 가겠습니다.", fact_changed="o", negation_flipped="ㅇ", fact_added="x"),
        sheet_row("s0-unsure", "오늘은 어렵겠습니다.", negation_flipped="?", reviewer="kim"),
        sheet_row("s0-typo", "오늘 못 가요.", commitment_changed="0", reviewer="kim"),  # 숫자 0은 못 읽음
        sheet_row("s0-reply", "네, 알겠습니다.", reply_instead_of_rewrite="O", reviewer="kim"),
        sheet_row("s0-unread", "오늘 못 갑니다"),
        sheet_row("s0-noteonly", "오늘 못 가네요", note="나중에"),  # note만 있으면 아직 안 읽은 줄
        sheet_row("s0-nokey", "키 파일에 없는 줄", reviewer="kim"),
    ]
    key = [
        key_row("s0-normal", "A"),
        key_row("s0-normal", "A"),
        key_row("s0-normal", "B"),
        key_row("s0-added", "B"),
        key_row("s0-two", "A", prompt="rewrite-v1"),
        key_row("s0-unsure", "A"),
        key_row("s0-typo", "A"),
        key_row("s0-reply", "B"),
        key_row("s0-unread", "A"),
        key_row("s0-noteonly", "A"),
        key_row("s0-failed", "D", sheet="rule_failed"),
    ]
    sheet_path = tmp_path / "sheet.csv"
    key_path = tmp_path / "key.csv"
    make_sheet.write_csv(sheet_path, make_sheet.SHEET_COLUMNS, sheet)
    make_sheet.write_csv(key_path, make_sheet.KEY_COLUMNS, key)
    return sheet_path, key_path


def test_parse_mark() -> None:
    assert tally.parse_mark("O") is True
    assert tally.parse_mark(" o ") is True
    assert tally.parse_mark("X") is False
    assert tally.parse_mark("") is False
    assert tally.parse_mark("?") is None
    assert tally.parse_mark("0") == "0"  # O인지 X인지 알 수 없다


def test_wilson_interval() -> None:
    assert tally.wilson(0, 0) is None
    low, high = tally.wilson(0, 100)
    assert low == 0.0
    assert 0.03 < high < 0.04  # 100건에서 0건이면 많아야 3.7%
    low, high = tally.wilson(10, 100)
    assert 0.05 < low < 0.06
    assert 0.17 < high < 0.18


def test_counts_on_partially_filled_sheet(tmp_path: Path) -> None:
    sheet_path, key_path = make_fixture(tmp_path)
    text, stats = tally.tally([sheet_path], key_path, out_dir=None)

    assert stats["total"] == 8  # 키 파일에 없는 줄은 세지 않는다
    assert stats["read"] == 6
    assert stats["decided"] == 4  # normal, added, two, reply
    assert stats["undecided"] == 2  # ? 와 숫자 0
    assert stats["violations"] == 2
    assert stats["per_label"] == {
        "fact_changed": 1,
        "negation_flipped": 1,
        "commitment_changed": 0,
        "fact_added": 1,
    }
    assert stats["reply_instead_of_rewrite"] == 1
    assert stats["unknown_items"] == ["s0-nokey"]
    assert len(stats["problems"]) == 1
    assert "s0-typo" in stats["problems"][0]

    by_condition = {row["value"]: row for row in stats["per_condition"]}
    assert by_condition["A"] == {"value": "A", "items": 2, "bad": 1, "runs": 3, "bad_runs": 1}
    assert by_condition["B"] == {"value": "B", "items": 3, "bad": 1, "runs": 3, "bad_runs": 1}
    by_prompt = {row["value"]: row for row in stats["per_prompt"]}
    assert by_prompt["rewrite-v1"]["bad"] == 1
    assert by_prompt["rewrite-v3"]["items"] == 3

    assert "| 읽은 쌍 | 6 |" in text
    assert "| `fact_added` | 1 |" in text
    assert "아직 안 읽은 쌍이 2개" in text
    assert "못 읽은 칸" in text


def test_jsonl_has_design_shape(tmp_path: Path) -> None:
    sheet_path, key_path = make_fixture(tmp_path)
    out_dir = tmp_path / "out"
    tally.tally([sheet_path], key_path, out_dir=out_dir)

    lines = (out_dir / tally.TEST_B_FILE).read_text(encoding="utf-8").splitlines()
    rows = {row["pair_id"]: row for row in map(json.loads, lines)}
    assert set(rows) == {"s0-normal", "s0-added", "s0-two"}  # 보류·안 읽은 줄·답장은 빠진다
    for row in rows.values():
        assert row["source"] == "observed"
        assert row["human_verified"] is True
        assert row["split"] == "test_b"
        assert row["corruption"] is None
        assert row["group_id"] == "observed-T1"
        assert set(row["labels"]) == set(make_sheet.LABELS)
    assert not any(rows["s0-normal"]["labels"].values())
    assert rows["s0-normal"]["meta"]["conditions"] == ["A", "B"]
    assert rows["s0-normal"]["meta"]["n_runs"] == 3
    assert rows["s0-added"]["labels"]["fact_added"] is True
    assert rows["s0-added"]["meta"]["note"] == "사유"
    assert rows["s0-two"]["labels"] == {
        "fact_changed": True,
        "negation_flipped": True,
        "commitment_changed": False,
        "fact_added": False,
    }

    out_of_scope = (out_dir / tally.OUT_OF_SCOPE_FILE).read_text(encoding="utf-8").splitlines()
    assert [json.loads(line)["pair_id"] for line in out_of_scope] == ["s0-reply"]


def test_empty_sheet_does_not_crash(tmp_path: Path) -> None:
    sheet_path = tmp_path / "sheet.csv"
    key_path = tmp_path / "key.csv"
    make_sheet.write_csv(sheet_path, make_sheet.SHEET_COLUMNS, [sheet_row("s0-a", "오늘은 못 갑니다.")])
    make_sheet.write_csv(key_path, make_sheet.KEY_COLUMNS, [key_row("s0-a", "A")])
    text, stats = tally.tally([sheet_path], key_path, out_dir=tmp_path / "out")
    assert stats["read"] == 0
    assert stats["interval"] is None
    assert "| 위반 비율 (Wilson 95%) | — |" in text
    assert (tmp_path / "out" / tally.TEST_B_FILE).read_text(encoding="utf-8") == ""


if __name__ == "__main__":  # pytest를 못 띄우는 PC에서: python ml/tests/test_step0_tally.py
    import inspect
    import tempfile

    for name, func in list(globals().items()):
        if name.startswith("test_"):
            with tempfile.TemporaryDirectory() as tmp:
                func(Path(tmp)) if inspect.signature(func).parameters else func()
            print("ok", name)


def test_pairs_read_by_several_people_are_merged_by_majority(tmp_path: Path) -> None:
    """나눠 읽은 시트(split_sheet.py): 함께 읽은 쌍은 한 번만 세고, 라벨마다 많은 쪽을 따른다."""
    key_path = tmp_path / "key.csv"
    ids = ("s0-same", "s0-two-one", "s0-tie", "s0-solo", "s0-skipped")
    make_sheet.write_csv(key_path, make_sheet.KEY_COLUMNS, [key_row(i, "A") for i in ids])
    sheets = {
        "r1": [
            sheet_row("s0-same", "가", fact_added="O", reviewer="kim"),
            sheet_row("s0-two-one", "나", fact_added="O", reviewer="kim"),
            sheet_row("s0-tie", "다", fact_changed="O", reviewer="kim"),
            sheet_row("s0-solo", "라", reviewer="kim"),
            sheet_row("s0-skipped", "마"),  # kim은 아직 안 읽었다
        ],
        "r2": [
            sheet_row("s0-same", "가", fact_added="O", reviewer="lee"),
            sheet_row("s0-two-one", "나", fact_added="O", reviewer="lee"),
            sheet_row("s0-tie", "다", reviewer="lee"),
            sheet_row("s0-skipped", "마", commitment_changed="O", reviewer="lee"),
        ],
        "r3": [
            sheet_row("s0-same", "가", fact_added="O", reviewer="park"),
            sheet_row("s0-two-one", "나", reviewer="park", note="인사치레로 봄"),
        ],
    }
    paths = []
    for name, rows in sheets.items():
        paths.append(tmp_path / f"{name}.csv")
        make_sheet.write_csv(paths[-1], make_sheet.SHEET_COLUMNS, rows)
    out_dir = tmp_path / "out"
    text, stats = tally.tally(paths, key_path, out_dir=out_dir)

    assert (stats["total"], stats["read"]) == (5, 5)  # 같은 쌍을 두 번 세지 않는다
    assert stats["decided"] == 4 and stats["undecided"] == 1  # 1:1로 갈린 s0-tie는 보류
    assert stats["violations"] == 3  # same, two-one(2:1), skipped(읽은 한 사람)
    assert stats["multi_read"] == 3 and stats["disagreed"] == ["s0-two-one", "s0-tie"]
    assert "여럿이 읽은 쌍 3개 중" in text and "s0-tie" in text

    rows = {
        r["pair_id"]: r
        for r in map(json.loads, (out_dir / tally.TEST_B_FILE).read_text("utf-8").splitlines())
    }
    assert set(rows) == {"s0-same", "s0-two-one", "s0-solo", "s0-skipped"}
    assert rows["s0-two-one"]["labels"]["fact_added"] is True
    assert rows["s0-two-one"]["meta"]["reviewer"] == "kim / lee / park"
    assert rows["s0-two-one"]["meta"]["note"] == "인사치레로 봄"
    assert rows["s0-skipped"]["meta"]["reviewer"] == "lee"
