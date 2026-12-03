"""블라인드 평가 스크립트 왕복: 결과 CSV → 평가자별 시트 → 채점 → 합치기 → summarize의 점수·선호."""

from __future__ import annotations

import csv
import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "evals"))

import summarize as sm  # noqa: E402

_spec = importlib.util.spec_from_file_location("make_blind_sheet", ROOT / "scripts" / "make_blind_sheet.py")
mbs = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mbs)


def _write(path: Path, rows: list[dict[str, str]]) -> Path:
    with path.open("w", encoding="utf-8-sig", newline="") as fp:
        w = csv.DictWriter(fp, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    return path


def _read(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as fp:
        return list(csv.DictReader(fp))


def _results(tmp: Path) -> Path:
    rows = []
    for case, original in (("E001", "내일 오전까지 보내드릴게요."), ("E003", "차 좀 빌려줄 수 있어?")):
        for cond in "ABCD":
            for rep in ("1", "2"):
                rows.append(
                    {
                        "case_id": case,
                        "condition": cond,
                        "repeat": rep,
                        "status": "recommended",
                        "result_text": f"{original} ({cond}{rep})",
                    }
                )
    return _write(tmp / "run.csv", rows)


def _cases(tmp: Path) -> Path:
    return _write(
        tmp / "cases.csv",
        [
            {
                "case_id": "E001",
                "relation": "팀장",
                "situation": "보고",
                "original_text": "내일 오전까지 보내드릴게요.",
            },
            {
                "case_id": "E003",
                "relation": "동생",
                "situation": "부탁",
                "original_text": "차 좀 빌려줄 수 있어?",
            },
        ],
    )


def test_scores_round_trip_with_three_raters(tmp_path: Path) -> None:
    results, cases = _results(tmp_path), _cases(tmp_path)
    args = ["build", str(results), "--cases", str(cases), "--repeats", "1", "--raters", "3"]
    assert mbs.main([*args, "--name", "t", "--out-dir", str(tmp_path)]) == 0
    sheets = [tmp_path / f"t-sheet-r{n}.csv" for n in (1, 2, 3)]
    assert (tmp_path / "t-key.csv").is_file() and all(p.is_file() for p in sheets)
    first = _read(sheets[0])
    assert len(first) == 2 * 4 + 2  # 사례 2 × 조건 4 (1회차만) + 원문 2
    assert "condition" not in first[0] and "관계_적합" in first[0]
    for n, path in enumerate(sheets, start=1):
        _write(
            path, [{**r, "관계_적합": str(n + 2), "자연스러움": "4", "수정_부담": "4"} for r in _read(path)]
        )
    assert mbs.main(["merge", *map(str, sheets)]) == 0
    merged = _read(tmp_path / "t-merged.csv")
    assert {r["rater"] for r in merged} == {"r1", "r2", "r3"}
    summary = sm.build_summary([], score_rows=merged)
    assert summary.scores is not None and round(summary.scores.overall["A"], 2) == 4.0


def test_pairs_round_trip_feeds_preference(tmp_path: Path) -> None:
    results, cases = _results(tmp_path), _cases(tmp_path)
    assert (
        mbs.main(
            ["pairs", str(results), "--cases", str(cases), "--raters", "2", "--name", "t"]
            + ["--out-dir", str(tmp_path)]
        )
        == 0
    )
    key = {k["pair_id"]: k for k in _read(tmp_path / "t-pairs-key.csv")}
    assert len(key) == 4  # 사례 2 × 회차 2
    for n in (1, 2):
        path = tmp_path / f"t-pairs-r{n}.csv"
        rows = _read(path)
        # r1은 늘 C, r2는 늘 A를 고른다
        want = "C" if n == 1 else "A"
        _write(
            path, [{**r, "고른_것(1/2/=)": "1" if key[r["pair_id"]]["side_1"] == want else "2"} for r in rows]
        )
    assert mbs.main(["merge-pairs", str(tmp_path / "t-pairs-r1.csv"), str(tmp_path / "t-pairs-r2.csv")]) == 0
    pref = sm.load_preference(tmp_path / "t-pairs-merged.csv")
    assert (pref.preferred, pref.total) == (4, 8)
