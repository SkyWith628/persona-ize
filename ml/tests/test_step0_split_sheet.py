"""0단계 시트 나누기: 함께 읽는 쌍은 모두에게, 나머지는 한 사람에게만 간다."""

from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "step0"))

import make_sheet  # noqa: E402
import split_sheet  # noqa: E402


def rows(n: int) -> list[dict[str, str]]:
    out = []
    for i in range(n):
        row = dict.fromkeys(make_sheet.SHEET_COLUMNS, "")
        row.update(item_id=f"s0-{i:03d}", relation="팀장", original="원문", rewritten=f"고친 문장 {i}")
        out.append(row)
    return out


def test_shared_pairs_go_to_everyone_and_the_rest_to_one_person() -> None:
    sheets = split_sheet.split(rows(205), reviewers=3, shared=30)
    assert sorted(len(s) for s in sheets) == [88, 88, 89]  # 30 + 175를 셋으로
    seen = Counter(row["item_id"] for sheet in sheets for row in sheet)
    assert len(seen) == 205  # 빠진 쌍이 없다
    assert Counter(seen.values()) == {3: 30, 1: 175}
    assert all(len({r["item_id"] for r in sheet}) == len(sheet) for sheet in sheets)


def test_split_is_deterministic_and_does_not_depend_on_input_order() -> None:
    first = split_sheet.split(rows(40), reviewers=3, shared=10)
    again = split_sheet.split(list(reversed(rows(40))), reviewers=3, shared=10)
    assert [[r["item_id"] for r in s] for s in first] == [[r["item_id"] for r in s] for s in again]
    # 함께 읽는 쌍이 시트마다 같은 자리에 있지 않다
    shared = {i for i, n in Counter(r["item_id"] for s in first for r in s).items() if n == 3}
    positions = [[i for i, r in enumerate(s) if r["item_id"] in shared] for s in first]
    assert positions[0] != positions[1]


def test_split_rejects_bad_numbers() -> None:
    with pytest.raises(ValueError):
        split_sheet.split(rows(5), reviewers=0, shared=0)
    with pytest.raises(ValueError):
        split_sheet.split(rows(5), reviewers=2, shared=6)


def test_cli_writes_blank_sheets_and_keeps_filled_ones(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    main_sheet = tmp_path / make_sheet.MAIN_SHEET
    make_sheet.write_csv(main_sheet, make_sheet.SHEET_COLUMNS, rows(20))
    args = ["--sheet", str(main_sheet), "--out-dir", str(tmp_path), "--shared", "5"]
    assert split_sheet.main(args) == 0
    written = sorted(tmp_path.glob(split_sheet.REVIEWER_GLOB))
    assert [p.name for p in written] == ["step0_sheet_r1.csv", "step0_sheet_r2.csv", "step0_sheet_r3.csv"]
    first = make_sheet.read_csv(written[0])
    assert tuple(first[0]) == make_sheet.SHEET_COLUMNS and len(first) == 10
    assert written[0].read_bytes().startswith(b"\xef\xbb\xbf")  # Excel이 한글을 그대로 연다

    first[0]["reviewer"] = "kim"
    make_sheet.write_csv(written[0], make_sheet.SHEET_COLUMNS, first)
    assert split_sheet.main(args) == 1  # 적은 칸이 있으면 덮어쓰지 않는다
    assert "step0_sheet_r1.csv" in capsys.readouterr().err
    assert make_sheet.read_csv(written[0])[0]["reviewer"] == "kim"


def test_limit_picks_a_fixed_subset_before_splitting() -> None:
    sheets = split_sheet.split(rows(580), reviewers=3, shared=25, limit=100)
    seen = Counter(row["item_id"] for sheet in sheets for row in sheet)
    assert len(seen) == 100 and Counter(seen.values()) == {3: 25, 1: 75}
    again = split_sheet.split(list(reversed(rows(580))), reviewers=3, shared=25, limit=100)
    assert {r["item_id"] for s in again for r in s} == set(seen)
    with pytest.raises(ValueError):
        split_sheet.split(rows(10), reviewers=3, shared=20, limit=15)
