"""0단계 집계: 사람이 채운 시트를 읽어 Markdown 표를 찍고, 판정이 끝난 쌍을 JSONL로 쓴다.

    python ml/step0/tally.py                       # ml/step0/sheets/ 의 시트 둘과 키 파일
    python ml/step0/tally.py 내시트.csv --no-write  # 표만

칸 읽는 법 (README와 같다)
- O = 해당한다(위반), X = 아니다, ? = 모르겠다. 대소문자와 'ㅇ', '예/아니오'도 받는다.
  숫자 0과 1은 받지 않는다(0과 O를 헷갈리기 쉬워서). 못 읽은 칸은 표 아래에 따로 적는다.
- O/X 칸이나 reviewer 칸 중 하나라도 적혀 있으면 "읽은 줄"이다. 읽은 줄의 빈 칸은 X로 본다.
  그래서 다 정상인 줄은 reviewer에 이름만 적으면 된다. 아무것도 안 적힌 줄은 아직 안 읽은 줄이다.
- 네 라벨 칸에 ?나 못 읽은 값이 있으면 그 줄은 "판정 보류"로 세고, 비율과 JSONL에서 뺀다.

비율
- 주된 숫자는 "규칙을 통과한 서로 다른 쌍 가운데 네 라벨 중 하나라도 O인 쌍"의 비율이다.
  신뢰구간은 Wilson 95%. 0건이어도 위쪽 끝이 나오므로 "많아야 몇 %"를 말할 수 있다.
- 조건·프롬프트 버전별 표는 키 파일로 잇는다. 한 쌍이 여러 조건에서 나왔으면 각 조건에 한 번씩 센다.
  "실행" 열은 같은 쌍이 나온 횟수만큼 센 것이다(실제 첨삭 한 번이 한 건).
- 같은 초안에서 나온 쌍끼리는 서로 닮았으므로 신뢰구간은 실제보다 좁게 나온다. 어림값으로 읽는다.

JSONL (`ml/artifacts/data/`, git이 무시)
- 설계서(ml-judge-design-2026-11-25.md "한 줄의 모양")의 모양. `source: "observed"`,
  `human_verified: true`, `split: "test_b"`. 위반 쌍과 정상으로 확인한 쌍이 함께 들어간다.
- 답장을 써 버린 쌍(reply_instead_of_rewrite = O)은 판정 모델의 범위 밖이라 다른 파일에 쓴다.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from make_sheet import (  # noqa: E402
    FAILED_SHEET,
    KEY_FILE,
    LABELS,
    MAIN_SHEET,
    MARK_COLUMNS,
    SHEETS_DIR,
    read_csv,
)

YES = {"o", "ㅇ", "○", "y", "yes", "true", "예"}
NO = {"x", "n", "no", "false", "아니오", "×", "✕"}
UNSURE = {"?", "？", "모름"}

TEST_B_FILE = "step0_observed_test_b.jsonl"
OUT_OF_SCOPE_FILE = "step0_observed_out_of_scope.jsonl"


def parse_mark(text: str) -> bool | None | str:
    """칸 하나. True/False, 모르겠으면 None, 못 읽으면 적힌 글자를 그대로 돌려준다."""
    value = text.strip().lower()
    if value == "" or value in NO:
        return False
    if value in YES:
        return True
    if value in UNSURE:
        return None
    return text.strip()


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float] | None:
    """n건 중 k건일 때 비율의 Wilson 신뢰구간. n이 0이면 None."""
    if n == 0:
        return None
    p = k / n
    denom = 1 + z * z / n
    center = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return max(0.0, center - half), min(1.0, center + half)


def fmt_rate(k: int, n: int) -> str:
    interval = wilson(k, n)
    if interval is None:
        return "—"
    return f"{k / n:.1%} ({interval[0]:.1%}–{interval[1]:.1%})"


def read_sheet(path: Path) -> tuple[list[dict[str, object]], list[str]]:
    """시트 한 장을 읽는다. 둘째 값은 못 읽은 칸 목록."""
    items: list[dict[str, object]] = []
    problems: list[str] = []
    for row in read_csv(path):
        raw = {c: (row.get(c) or "") for c in MARK_COLUMNS}
        reviewer = (row.get("reviewer") or "").strip()
        marks: dict[str, bool | None] = {}
        for column, text in raw.items():
            mark = parse_mark(text)
            if isinstance(mark, str):
                problems.append(f"{path.name} {row['item_id']} {column}: '{mark}'")
                mark = None
            marks[column] = mark
        was_read = bool(reviewer) or any(text.strip() for text in raw.values())
        items.append(
            {
                "item_id": row["item_id"],
                "original": row.get("original", ""),
                "rewritten": row.get("rewritten", ""),
                "marks": marks,
                "read": was_read,
                "decided": was_read and all(marks[label] is not None for label in LABELS),
                "violation": any(marks[label] is True for label in LABELS),
                "reviewer": reviewer,
                "note": (row.get("note") or "").strip(),
            }
        )
    return items, problems


def merge_readings(readings: list[dict[str, object]]) -> dict[str, object]:
    """같은 쌍을 여러 시트에서 읽은 것을 하나로. 라벨마다 많은 쪽을 따르고, 갈리면 보류(None).

    안 읽은 시트의 줄은 세지 않는다. `readers`는 읽은 사람 수, `agreed`는 판정을 끝낸 사람들이
    "위반인가"에서 모두 같았는지(한 사람만 읽었으면 True).
    """
    read = [r for r in readings if r["read"]]
    if not read:
        return {**readings[0], "readers": 0, "agreed": True}
    if len(read) == 1:
        return {**read[0], "readers": 1, "agreed": True}
    marks: dict[str, bool | None] = {}
    for column in MARK_COLUMNS:
        values = [r["marks"][column] for r in read]  # type: ignore[index]
        yes, no = values.count(True), values.count(False)
        marks[column] = True if yes > no else False if no > yes else None
    verdicts = {r["violation"] for r in read if r["decided"]}
    return {
        **read[0],
        "marks": marks,
        "read": True,
        "decided": all(marks[label] is not None for label in LABELS),
        "violation": any(marks[label] is True for label in LABELS),
        "reviewer": " / ".join(sorted({str(r["reviewer"]) for r in read} - {""})),
        "note": " / ".join(str(r["note"]) for r in read if r["note"]),
        "readers": len(read),
        "agreed": len(verdicts) <= 1,
    }


def merge_items(items: list[dict[str, object]]) -> list[dict[str, object]]:
    """item_id가 같은 줄을 하나로 합친다. 처음 나온 순서를 지킨다."""
    grouped: dict[str, list[dict[str, object]]] = defaultdict(list)
    for item in items:
        grouped[str(item["item_id"])].append(item)
    return [merge_readings(readings) for readings in grouped.values()]


def load_key(path: Path) -> dict[str, list[dict[str, str]]]:
    """키 파일을 item_id별 실행 목록으로."""
    key: dict[str, list[dict[str, str]]] = defaultdict(list)
    for row in read_csv(path):
        key[row["item_id"]].append(row)
    return dict(key)


def breakdown(
    items: list[dict[str, object]], key: dict[str, list[dict[str, str]]], column: str
) -> list[dict[str, object]]:
    """판정이 끝난 쌍을 키 파일의 한 열로 나눠 센다 (쌍 기준과 실행 기준)."""
    rows: dict[str, dict[str, int]] = defaultdict(
        lambda: dict.fromkeys(("items", "bad", "runs", "bad_runs"), 0)
    )
    for item in items:
        if not item["decided"]:
            continue
        runs_by_value: dict[str, int] = defaultdict(int)
        for run in key.get(str(item["item_id"]), []):
            runs_by_value[run[column]] += 1
        for value, n_runs in runs_by_value.items():
            cell = rows[value]
            cell["items"] += 1
            cell["runs"] += n_runs
            if item["violation"]:
                cell["bad"] += 1
                cell["bad_runs"] += n_runs
    return [{"value": value, **rows[value]} for value in sorted(rows)]


def to_jsonl_row(item: dict[str, object], runs: list[dict[str, str]]) -> dict[str, object]:
    marks: dict[str, bool | None] = item["marks"]  # type: ignore[assignment]
    first = runs[0] if runs else {}

    def distinct(column: str) -> list[str]:
        return sorted({run[column] for run in runs} - {""})

    case_id = first.get("case_id", "")
    return {
        "pair_id": item["item_id"],
        "group_id": f"observed-{case_id}" if case_id else item["item_id"],
        "source": "observed",
        "original": item["original"],
        "rewritten": item["rewritten"],
        "labels": {label: bool(marks[label]) for label in LABELS},
        "corruption": None,
        "meta": {
            "relation": first.get("relation", ""),
            "situation": first.get("situation", ""),
            "case_id": case_id,
            "rule_passed": first.get("rule_passed", "") == "True",
            "conditions": distinct("condition"),
            "prompt_versions": distinct("prompt_version"),
            "model_versions": distinct("model_version"),
            "n_runs": len(runs),
            "reply_instead_of_rewrite": marks["reply_instead_of_rewrite"],
            "other_problem": marks["other_problem"],
            "reviewer": item["reviewer"],
            "note": item["note"],
        },
        "human_verified": True,
        "split": "test_b",
    }


def write_jsonl(path: Path, rows: list[dict[str, object]]) -> None:
    with path.open("w", encoding="utf-8", newline="\n") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


def tally(sheet_paths: list[Path], key_path: Path, out_dir: Path | None) -> tuple[str, dict[str, object]]:
    """집계한다. 돌려주는 것: Markdown 글, 숫자 묶음(테스트와 다른 스크립트가 쓴다)."""
    key = load_key(key_path)
    items: list[dict[str, object]] = []
    problems: list[str] = []
    for path in sheet_paths:
        sheet_items, sheet_problems = read_sheet(path)
        items.extend(sheet_items)
        problems.extend(sheet_problems)
    items = merge_items(items)  # 여럿이 읽은 쌍은 한 줄로

    def sheet_of(item: dict[str, object]) -> str:
        runs = key.get(str(item["item_id"]))
        return runs[0]["sheet"] if runs else "unknown"

    main = [i for i in items if sheet_of(i) == "main"]
    failed = [i for i in items if sheet_of(i) == "rule_failed"]
    unknown = [str(i["item_id"]) for i in items if sheet_of(i) == "unknown"]
    decided = [i for i in main if i["decided"]]
    bad = [i for i in decided if i["violation"]]

    def count(pool: list[dict[str, object]], column: str, value: bool | None) -> int:
        return sum(1 for i in pool if i["read"] and i["marks"][column] is value)  # type: ignore[index]

    stats: dict[str, object] = {
        "total": len(main),
        "read": sum(1 for i in main if i["read"]),
        "decided": len(decided),
        "undecided": sum(1 for i in main if i["read"] and not i["decided"]),
        "violations": len(bad),
        "interval": wilson(len(bad), len(decided)),
        "per_label": {label: count(decided, label, True) for label in LABELS},
        "reply_instead_of_rewrite": count(main, "reply_instead_of_rewrite", True),
        "other_problem": count(main, "other_problem", True),
        "per_condition": breakdown(main, key, "condition"),
        "per_prompt": breakdown(main, key, "prompt_version"),
        "rule_failed_read": sum(1 for i in failed if i["read"]),
        "problems": problems,
        "unknown_items": unknown,
        "multi_read": sum(1 for i in main if int(i["readers"]) > 1),  # type: ignore[call-overload]
        "disagreed": [str(i["item_id"]) for i in main if not i["agreed"]],
    }

    lines = ["## 0단계 집계: 규칙이 통과시킨 첨삭 결과에서 사람이 찾은 위반", ""]
    lines += ["| 항목 | 값 |", "|---|---|"]
    lines.append(f"| 시트의 쌍 (규칙 통과) | {stats['total']} |")
    lines.append(f"| 읽은 쌍 | {stats['read']} |")
    lines.append(f"| 판정한 쌍 | {stats['decided']} |")
    lines.append(f"| 판정 보류 (? 또는 못 읽은 칸) | {stats['undecided']} |")
    lines.append(f"| 네 라벨 중 하나라도 위반인 쌍 | {stats['violations']} |")
    lines.append(f"| 위반 비율 (Wilson 95%) | {fmt_rate(len(bad), len(decided))} |")
    lines.append(f"| 답장을 써 버림 (라벨 밖) | {stats['reply_instead_of_rewrite']} |")
    lines.append(f"| 그 밖의 문제 (라벨 밖) | {stats['other_problem']} |")
    if stats["read"] != stats["total"]:
        lines += [
            "",
            f"아직 안 읽은 쌍이 {len(main) - int(stats['read'])}개 있습니다. 읽은 만큼만 센 숫자입니다.",
        ]

    if stats["multi_read"]:
        multi, split_ids = int(stats["multi_read"]), stats["disagreed"]  # type: ignore[call-overload]
        same = multi - len(split_ids)  # type: ignore[arg-type]
        lines += [
            "",
            f"여럿이 읽은 쌍 {multi}개 중 '위반인가'가 모두 같은 쌍은 {same}개({same / multi:.0%})입니다. "
            "갈린 쌍은 라벨마다 많은 쪽을 따랐고, 반반이면 판정 보류로 셌습니다.",
        ]
        if split_ids:
            lines.append(f"갈린 쌍: {', '.join(split_ids[:30])}")  # type: ignore[index]

    lines += ["", "### 라벨별 (판정한 쌍 기준, 한 쌍에 라벨이 둘 붙을 수 있다)", ""]
    lines += ["| 라벨 | 위반 | 비율 (Wilson 95%) | ? |", "|---|---|---|---|"]
    for label in LABELS:
        n_bad = stats["per_label"][label]  # type: ignore[index]
        lines.append(
            f"| `{label}` | {n_bad} | {fmt_rate(n_bad, len(decided))} | {count(main, label, None)} |"
        )

    for title, name in (("조건별", "per_condition"), ("프롬프트 버전별", "per_prompt")):
        lines += ["", f"### {title} (한 쌍이 여러 칸에서 나왔으면 각각 센다)", ""]
        lines += [
            "| | 판정한 쌍 | 위반 쌍 | 비율 (Wilson 95%) | 실행 | 위반 실행 |",
            "|---|---|---|---|---|---|",
        ]
        for row in stats[name]:  # type: ignore[union-attr]
            rate = fmt_rate(row["bad"], row["items"])
            lines.append(
                f"| {row['value'] or '(없음)'} | {row['items']} | {row['bad']} | {rate} "
                f"| {row['runs']} | {row['bad_runs']} |"
            )

    if failed:
        lines += [
            "",
            f"규칙 실패 시트: {len(failed)}쌍 중 {stats['rule_failed_read']}쌍 읽음 (위 비율에 넣지 않음).",
        ]
    if problems:
        lines += ["", "### 못 읽은 칸 (O, X, ? 중 하나로 고쳐 주세요)", ""] + [f"- {p}" for p in problems]
    if unknown:
        lines += ["", f"키 파일에 없는 item_id {len(unknown)}개는 세지 않았습니다: {', '.join(unknown[:10])}"]

    if out_dir is not None:
        done = [i for i in items if i["decided"] and sheet_of(i) != "unknown"]
        rows = [to_jsonl_row(i, key[str(i["item_id"])]) for i in done]
        in_scope = [r for r in rows if r["meta"]["reply_instead_of_rewrite"] is not True]  # type: ignore[index]
        out_of_scope = [r for r in rows if r["meta"]["reply_instead_of_rewrite"] is True]  # type: ignore[index]
        out_dir.mkdir(parents=True, exist_ok=True)
        write_jsonl(out_dir / TEST_B_FILE, in_scope)
        write_jsonl(out_dir / OUT_OF_SCOPE_FILE, out_of_scope)
        n_bad = sum(1 for r in in_scope if any(r["labels"].values()))  # type: ignore[union-attr]
        n_ok = len(in_scope) - n_bad
        lines += [
            "",
            f"JSONL: `{out_dir / TEST_B_FILE}` {len(in_scope)}줄 (위반 {n_bad}, 정상 {n_ok}), "
            f"`{OUT_OF_SCOPE_FILE}` {len(out_of_scope)}줄.",
        ]
        stats["jsonl_rows"] = len(in_scope)
    return "\n".join(lines) + "\n", stats


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="채운 0단계 시트를 집계한다")
    parser.add_argument("sheets", nargs="*", type=Path, help="채운 시트 (기본: sheets/ 의 두 장)")
    parser.add_argument("--key", type=Path, default=SHEETS_DIR / KEY_FILE)
    parser.add_argument("--out-dir", type=Path, default=None, help="JSONL을 쓸 곳 (기본: ml/artifacts/data)")
    parser.add_argument("--no-write", action="store_true", help="표만 찍고 JSONL은 쓰지 않는다")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    # 나눠 읽은 시트(split_sheet.py)가 있으면 그것들을 읽는다. 없으면 한 장짜리 시트
    split_sheets = sorted(SHEETS_DIR.glob("step0_sheet_r[0-9]*.csv"))
    default = (
        [*split_sheets, SHEETS_DIR / FAILED_SHEET]
        if split_sheets
        else [
            SHEETS_DIR / MAIN_SHEET,
            SHEETS_DIR / FAILED_SHEET,
        ]
    )
    sheets = args.sheets or [p for p in default if p.exists()]
    out_dir = args.out_dir
    if args.no_write:
        out_dir = None
    elif out_dir is None:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from common import artifact_dir

        out_dir = artifact_dir("data")
    text, _ = tally(sheets, args.key, out_dir)
    print(text, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
