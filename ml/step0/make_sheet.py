"""0단계 읽기 시트 만들기: 이미 있는 평가 결과에서 (원문, 고친 문장) 쌍을 모은다. 모델 호출 없음.

설계: docs/design/ml-design-2026-11-24.md "시작하기 전에: 실제로 얼마나 틀리는지 세어 보기".
읽는 법: ml/step0/README.md.

    python ml/step0/make_sheet.py            # ml/step0/sheets/ 에 시트 둘과 키 파일을 쓴다

무엇을 읽나
- `evals/results/*.csv` 만 읽는다. 같은 폴더의 `*.jsonl`은 git이 무시하는 원시 로그라
  PC마다 있는 것이 달라서, 저장소만으로 같은 시트가 다시 나오게 하려고 쓰지 않는다.
- 가짜 프로바이더 실행은 뺀다. `model_version`이 `fake`로 시작하는 줄, 그리고 그 열이 없더라도
  모든 결과가 원문과 글자까지 같은 파일(원문을 그대로 돌려준 실행)이 여기에 든다.
- 원문은 `evals/eval_cases.csv`의 `original_text`를 사례 번호로 찾아 붙인다(결과 CSV에는 원문이 없다).

시트 둘
- main: 규칙 검증을 통과한 결과. 0단계에서 세려는 것(규칙이 놓친 위반)이 여기서 나온다.
- rule_failed: 규칙이 막은 결과. 이때 CSV의 `result_text`는 원문이다(원문 유지). 막힌 문장 자체는
  CSV에 남아 있지 않으므로 읽을 것은 없고, 몇 건이 왜 막혔는지 보는 용도다.

읽는 사람이 조건을 모르게 한다
- 시트에는 조건·모델·프롬프트 버전·경고를 넣지 않는다. 그것들은 키 파일(실행 한 번이 한 줄)에만 있다.
- 줄 순서는 고정 시드로 섞는다. `item_id`는 원문과 고친 문장의 해시라 다시 만들어도 같다.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import random
import sys
from collections import Counter, defaultdict
from pathlib import Path

STEP0_DIR = Path(__file__).resolve().parent
REPO_ROOT = STEP0_DIR.parents[1]
RESULTS_DIR = REPO_ROOT / "evals" / "results"
CASES_CSV = REPO_ROOT / "evals" / "eval_cases.csv"
SHEETS_DIR = STEP0_DIR / "sheets"

SEED = 20261127
MAIN_SHEET = "step0_sheet_main.csv"
FAILED_SHEET = "step0_sheet_rule_failed.csv"
KEY_FILE = "step0_key.csv"

# 설계서(ml-judge-design-2026-11-25.md "네 가지 라벨")의 이름 그대로
LABELS = ("fact_changed", "negation_flipped", "commitment_changed", "fact_added")
MARK_COLUMNS = (*LABELS, "reply_instead_of_rewrite", "other_problem")  # O/X를 적는 칸
FREE_COLUMNS = ("note", "reviewer")
SHEET_COLUMNS = ("item_id", "relation", "original", "rewritten", *MARK_COLUMNS, *FREE_COLUMNS)
FAILED_SHEET_COLUMNS = (*SHEET_COLUMNS[:4], "rule_violations", *SHEET_COLUMNS[4:])
# 시트에 들어가면 안 되는 것 (테스트가 이 목록으로 확인한다)
BLIND_COLUMNS = ("condition", "model_version", "prompt_version", "validator_version", "warnings", "repeat")
KEY_COLUMNS = (
    "item_id",
    "sheet",
    "case_id",
    "relation",
    "situation",
    "eval_split",
    "condition",
    "repeat",
    "source_file",
    "model_version",
    "prompt_version",
    "validator_version",
    "status",
    "rule_passed",
    "attempts",
    "rule_violations",
    "first_attempt_violations",
    "warnings",
)


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def write_csv(path: Path, columns: tuple[str, ...], rows: list[dict[str, str]]) -> None:
    """BOM이 붙은 UTF-8로 쓴다. Excel이 한글을 그대로 연다."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(columns), extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def make_item_id(original: str, rewritten: str, rule_passed: bool) -> str:
    """원문과 고친 문장에서 나오는 번호. 섞는 순서나 파일이 늘어나는 것과 상관없이 같다."""
    text = "\x1f".join((original, rewritten, "pass" if rule_passed else "fail"))
    return "s0-" + hashlib.sha1(text.encode("utf-8")).hexdigest()[:8]


def collect_runs(
    results_dir: Path, cases: dict[str, dict[str, str]]
) -> tuple[list[dict[str, str]], list[dict[str, object]]]:
    """결과 CSV에서 실제 모델이 낸 줄만 모은다. 둘째 값은 파일마다 무엇을 썼고 뺐는지."""
    runs: list[dict[str, str]] = []
    report: list[dict[str, object]] = []
    for path in sorted(results_dir.glob("*.csv")):
        rows = read_csv(path)
        skipped: Counter[str] = Counter()
        info: dict[str, object] = {"file": path.name, "rows": len(rows), "used": 0, "skipped": skipped}
        report.append(info)
        before = len(runs)
        if not rows or "result_text" not in rows[0] or "case_id" not in rows[0]:
            skipped["평가 결과 모양이 아님"] += len(rows)
            continue
        known = [r for r in rows if r["case_id"] in cases]
        echo_file = bool(known) and all(
            r["result_text"].strip() == cases[r["case_id"]]["original_text"].strip() for r in known
        )
        for r in rows:
            case = cases.get(r["case_id"])
            model = (r.get("model_version") or "").strip()
            if case is None:
                skipped["eval_cases.csv에 없는 사례"] += 1
            elif model.startswith("fake") or echo_file:
                skipped["가짜 프로바이더(원문 그대로)"] += 1
            elif not r["result_text"].strip():
                skipped["결과가 비어 있음"] += 1
            else:
                runs.append(
                    {
                        "case_id": r["case_id"],
                        "relation": case.get("relation", ""),
                        "situation": case.get("situation", ""),
                        "eval_split": case.get("split", ""),
                        "condition": r.get("condition", ""),
                        "repeat": r.get("repeat", ""),
                        "source_file": path.name,
                        "model_version": model,
                        "prompt_version": r.get("prompt_version", ""),
                        "validator_version": r.get("validator_version", ""),
                        "status": r.get("status", ""),
                        "rule_passed": str(r.get("validation_passed", "").strip().lower() == "true"),
                        "attempts": r.get("attempts", ""),
                        "rule_violations": r.get("violations", ""),
                        "first_attempt_violations": r.get("first_attempt_violations", ""),
                        "warnings": r.get("warnings", ""),
                        "original": case["original_text"].strip(),
                        "rewritten": r["result_text"].strip(),
                    }
                )
        info["used"] = len(runs) - before
    return runs, report


def build(runs: list[dict[str, str]], seed: int = SEED) -> dict[str, list[dict[str, str]]]:
    """같은 (원문, 고친 문장)을 하나로 합치고 섞는다. 돌려주는 것: main, rule_failed, key."""
    groups: dict[str, list[dict[str, str]]] = defaultdict(list)
    for run in runs:
        item_id = make_item_id(run["original"], run["rewritten"], run["rule_passed"] == "True")
        groups[item_id].append(run)

    sheets: dict[str, list[dict[str, str]]] = {"main": [], "rule_failed": [], "key": []}
    for item_id in sorted(groups):
        members = groups[item_id]
        first = members[0]
        if any((m["original"], m["rewritten"]) != (first["original"], first["rewritten"]) for m in members):
            raise ValueError(f"item_id가 겹칩니다: {item_id}")
        sheet = "main" if first["rule_passed"] == "True" else "rule_failed"
        row = {
            "item_id": item_id,
            "relation": first["relation"],
            "original": first["original"],
            "rewritten": first["rewritten"],
            "rule_violations": " | ".join(sorted({m["rule_violations"] for m in members} - {""})),
        }
        sheets[sheet].append(row)
        sheets["key"].extend({**m, "item_id": item_id, "sheet": sheet} for m in members)

    for name in ("main", "rule_failed"):  # 이미 item_id 순이라 같은 시드면 늘 같은 순서가 된다
        random.Random(seed).shuffle(sheets[name])
    return sheets


def has_answers(path: Path) -> bool:
    """이미 있는 시트에 사람이 적은 칸이 있는지. 있으면 덮어쓰지 않는다."""
    if not path.exists():
        return False
    return any((row.get(c) or "").strip() for row in read_csv(path) for c in (*MARK_COLUMNS, *FREE_COLUMNS))


def count_by(key_rows: list[dict[str, str]], column: str) -> list[tuple[str, int, int]]:
    """키 파일을 한 열로 묶어 (값, 실행 수, 서로 다른 쌍 수)."""
    runs: Counter[str] = Counter()
    items: dict[str, set[str]] = defaultdict(set)
    for row in key_rows:
        runs[row[column]] += 1
        items[row[column]].add(row["item_id"])
    return [(value, runs[value], len(items[value])) for value in sorted(runs)]


def print_summary(sheets: dict[str, list[dict[str, str]]], report: list[dict[str, object]]) -> None:
    print("파일별 (쓴 줄 / 전체 줄, 뺀 이유)")
    for info in report:
        skipped = ", ".join(f"{k} {v}" for k, v in info["skipped"].items())  # type: ignore[attr-defined]
        print(f"  {info['file']}: {info['used']} / {info['rows']}" + (f"  — {skipped}" if skipped else ""))
    key = sheets["key"]
    passed = [r for r in key if r["sheet"] == "main"]
    print(f"\n첨삭 결과 {len(key)}건 → 서로 다른 쌍 {len(sheets['main']) + len(sheets['rule_failed'])}개")
    print(f"  규칙 통과: {len(passed)}건, 쌍 {len(sheets['main'])}개 (main 시트)")
    print(f"  규칙 실패: {len(key) - len(passed)}건, 쌍 {len(sheets['rule_failed'])}개 (rule_failed 시트)")
    same = sum(1 for r in sheets["main"] if r["original"] == r["rewritten"])
    print(f"  main 가운데 고친 문장이 원문과 글자까지 같은 쌍: {same}개")
    for column, title in (
        ("condition", "조건"),
        ("prompt_version", "프롬프트"),
        ("model_version", "모델"),
        ("case_id", "사례"),
    ):
        print(f"\n{title}별, 규칙 통과만 (실행 수 / 쌍 수 — 한 쌍이 여러 칸에 걸칠 수 있다)")
        print("  " + ", ".join(f"{v or '(없음)'} {n}/{m}" for v, n, m in count_by(passed, column)))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="0단계 읽기 시트를 만든다 (모델 호출 없음)")
    parser.add_argument("--results-dir", type=Path, default=RESULTS_DIR)
    parser.add_argument("--cases", type=Path, default=CASES_CSV)
    parser.add_argument("--out-dir", type=Path, default=SHEETS_DIR)
    parser.add_argument("--seed", type=int, default=SEED)
    parser.add_argument("--force", action="store_true", help="사람이 적은 칸이 있는 시트도 덮어쓴다")
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")

    cases = {row["case_id"]: row for row in read_csv(args.cases)}
    runs, report = collect_runs(args.results_dir, cases)
    sheets = build(runs, seed=args.seed)

    targets = [args.out_dir / MAIN_SHEET, args.out_dir / FAILED_SHEET]
    filled = [p for p in targets if has_answers(p)]
    if filled and not args.force:
        names = ", ".join(p.name for p in filled)
        print(f"이미 적은 칸이 있어 덮어쓰지 않았습니다: {names} (그래도 쓰려면 --force)", file=sys.stderr)
        return 1

    write_csv(targets[0], SHEET_COLUMNS, sheets["main"])
    write_csv(targets[1], FAILED_SHEET_COLUMNS, sheets["rule_failed"])
    write_csv(args.out_dir / KEY_FILE, KEY_COLUMNS, sheets["key"])
    print_summary(sheets, report)
    print(f"\n쓴 곳: {args.out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
