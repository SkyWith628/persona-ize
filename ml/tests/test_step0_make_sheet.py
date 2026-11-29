"""0단계 시트 만들기: 작은 결과 파일로 합치기·가리기·섞기를 확인한다. 모델 호출 없음."""

from __future__ import annotations

import csv
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "step0"))

import make_sheet  # noqa: E402

CASES = [
    {
        "case_id": "T1",
        "relation": "팀장",
        "situation": "거절",
        "original_text": "오늘 못 가요",
        "split": "dev",
    },
    {
        "case_id": "T2",
        "relation": "친구",
        "situation": "부탁",
        "original_text": "내일 3시에 봐",
        "split": "dev",
    },
]
RESULT_COLUMNS = [
    "case_id",
    "condition",
    "repeat",
    "status",
    "validation_passed",
    "violations",
    "result_text",
    "attempts",
    "model_version",
    "prompt_version",
    "warnings",
]


def run_row(case_id: str, condition: str, repeat: int, text: str, **extra: str) -> dict[str, str]:
    row = {
        "case_id": case_id,
        "condition": condition,
        "repeat": str(repeat),
        "status": "recommended",
        "validation_passed": "True",
        "violations": "",
        "result_text": text,
        "attempts": "1",
        "model_version": "claude-test",
        "prompt_version": "rewrite-v3",
        "warnings": "",
    }
    row.update(extra)
    return row


def write_rows(path: Path, columns: list[str], rows: list[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)


def make_fixture(tmp_path: Path) -> tuple[Path, Path]:
    cases = tmp_path / "eval_cases.csv"
    write_rows(cases, list(CASES[0]), CASES)
    results = tmp_path / "results"
    real = [
        run_row("T1", "A", 1, "오늘은 못 갑니다."),
        run_row("T1", "B", 1, "오늘은 못 갑니다."),  # 같은 쌍, 다른 조건
        run_row("T1", "B", 2, "몸이 안 좋아서 오늘 못 갑니다.", warnings="사유를 덧붙였습니다"),
        run_row("T2", "C", 1, "내일 3시에 보자!"),
        run_row("T2", "D", 1, "내일 3시에 봐"),  # 원문과 같지만 규칙 통과 → main
        run_row(
            "T2",
            "D",
            2,
            "내일 3시에 봐",  # 규칙 실패로 원문 유지 → rule_failed, 위와 합치지 않는다
            status="fallback_original",
            validation_passed="False",
            violations="약속 표현이 없습니다.",
        ),
        run_row("T9", "A", 1, "사례표에 없는 사례"),
    ]
    write_rows(results / "eval-real.csv", RESULT_COLUMNS, real)
    fake = [run_row(c["case_id"], "A", 1, c["original_text"], model_version="fake-echo") for c in CASES]
    write_rows(results / "eval-fake.csv", RESULT_COLUMNS, fake)
    # model_version 열이 없어도, 전부 원문 그대로면 가짜 실행으로 본다
    old_columns = [c for c in RESULT_COLUMNS if c != "model_version"]
    old_fake = [{k: v for k, v in row.items() if k != "model_version"} for row in fake]
    write_rows(results / "eval-old-echo.csv", old_columns, old_fake)
    return results, cases


def build_fixture(tmp_path: Path, seed: int = 7) -> dict[str, list[dict[str, str]]]:
    results, cases_path = make_fixture(tmp_path)
    cases = {row["case_id"]: row for row in make_sheet.read_csv(cases_path)}
    runs, _ = make_sheet.collect_runs(results, cases)
    return make_sheet.build(runs, seed=seed)


def test_fake_runs_and_unknown_cases_are_skipped(tmp_path: Path) -> None:
    results, cases_path = make_fixture(tmp_path)
    cases = {row["case_id"]: row for row in make_sheet.read_csv(cases_path)}
    runs, report = make_sheet.collect_runs(results, cases)
    assert len(runs) == 6
    assert {run["source_file"] for run in runs} == {"eval-real.csv"}
    used = {info["file"]: info["used"] for info in report}
    assert used == {"eval-fake.csv": 0, "eval-old-echo.csv": 0, "eval-real.csv": 6}


def test_identical_pairs_are_merged_and_runs_kept_in_key(tmp_path: Path) -> None:
    sheets = build_fixture(tmp_path)
    assert len(sheets["main"]) == 4
    assert len(sheets["rule_failed"]) == 1
    assert len(sheets["key"]) == 6  # 실행 한 번이 한 줄

    merged = [r for r in sheets["main"] if r["rewritten"] == "오늘은 못 갑니다."]
    assert len(merged) == 1
    provenance = [k for k in sheets["key"] if k["item_id"] == merged[0]["item_id"]]
    assert sorted(k["condition"] for k in provenance) == ["A", "B"]

    # 글자가 같아도 규칙 통과와 실패는 다른 항목이다
    same_text = [k for k in sheets["key"] if k["rewritten"] == "내일 3시에 봐"]
    assert {k["sheet"] for k in same_text} == {"main", "rule_failed"}
    assert len({k["item_id"] for k in same_text}) == 2
    assert sheets["rule_failed"][0]["rule_violations"] == "약속 표현이 없습니다."


def test_written_sheet_is_blind_and_opens_in_excel(tmp_path: Path) -> None:
    results, cases = make_fixture(tmp_path)
    out = tmp_path / "sheets"
    assert make_sheet.main(["--results-dir", str(results), "--cases", str(cases), "--out-dir", str(out)]) == 0

    main_path = out / make_sheet.MAIN_SHEET
    assert main_path.read_bytes().startswith(b"\xef\xbb\xbf")  # BOM
    for name in (make_sheet.MAIN_SHEET, make_sheet.FAILED_SHEET):
        rows = make_sheet.read_csv(out / name)
        for column in make_sheet.BLIND_COLUMNS:
            assert column not in rows[0]
        for row in rows:
            assert all(row[c] == "" for c in (*make_sheet.MARK_COLUMNS, "note", "reviewer"))
    text = main_path.read_text(encoding="utf-8-sig")
    assert "claude-test" not in text
    assert "사유를 덧붙였습니다" not in text  # 모델의 경고는 키 파일에만

    key = make_sheet.read_csv(out / make_sheet.KEY_FILE)
    main_ids = {row["item_id"] for row in make_sheet.read_csv(main_path)}
    assert main_ids == {k["item_id"] for k in key if k["sheet"] == "main"}
    assert any(k["warnings"] == "사유를 덧붙였습니다" for k in key)


def test_shuffle_is_deterministic_and_ids_do_not_depend_on_it(tmp_path: Path) -> None:
    first = [r["item_id"] for r in build_fixture(tmp_path / "a", seed=7)["main"]]
    again = [r["item_id"] for r in build_fixture(tmp_path / "b", seed=7)["main"]]
    assert first == again
    orders = {
        tuple(r["item_id"] for r in build_fixture(tmp_path / f"s{s}", seed=s)["main"]) for s in range(8)
    }
    assert len(orders) > 1  # 시드가 다르면 순서가 달라진다
    assert all(sorted(order) == sorted(first) for order in orders)  # 번호는 그대로
    assert first[0] == make_sheet.make_item_id(
        *next((r["original"], r["rewritten"]) for r in build_fixture(tmp_path / "c")["main"]), True
    )


def test_filled_sheet_is_not_overwritten(tmp_path: Path) -> None:
    results, cases = make_fixture(tmp_path)
    out = tmp_path / "sheets"
    args = ["--results-dir", str(results), "--cases", str(cases), "--out-dir", str(out)]
    assert make_sheet.main(args) == 0
    main_path = out / make_sheet.MAIN_SHEET
    rows = make_sheet.read_csv(main_path)
    rows[0]["reviewer"] = "kim"
    make_sheet.write_csv(main_path, make_sheet.SHEET_COLUMNS, rows)

    assert make_sheet.main(args) == 1
    assert make_sheet.read_csv(main_path)[0]["reviewer"] == "kim"
    assert make_sheet.main([*args, "--force"]) == 0
    assert make_sheet.read_csv(main_path)[0]["reviewer"] == ""


if __name__ == "__main__":  # pytest를 못 띄우는 PC에서: python ml/tests/test_step0_make_sheet.py
    import tempfile

    for name, func in list(globals().items()):
        if name.startswith("test_"):
            with tempfile.TemporaryDirectory() as tmp:
                func(Path(tmp))
            print("ok", name)
