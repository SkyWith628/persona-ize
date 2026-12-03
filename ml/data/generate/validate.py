"""생성된 JSONL 검사기. 하나라도 어긋나면 0이 아닌 값으로 끝난다.

    python -m data.generate.validate <jsonl> [--eval-cases <csv>] [--no-eval-check]

보는 것:
- 줄의 모양(설계서 "한 줄의 모양")과 값의 종류.
- 정답과 `corruption`이 맞는가. 정상 쌍은 네 라벨이 모두 아니오이고 `corruption`이 null.
- 위반 쌍의 원문과 고친 문장이 다른가.
- 같은 초안(`group_id`)과 같은 상황 틀(`meta.template_id`)이 한 묶음에만 있는가.
- 평가 사례(`evals/eval_cases.csv`)의 원문과 겹치지 않는가.
- 겹치는 쌍, 겹치는 초안.
- 묶음별·종류별 건수 (이건 알려 주기만 한다).

모델을 부르지 않는다. 표준 라이브러리만 쓴다.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .paths import DEFAULT_EVAL_CASES, eval_keys, load_eval_originals, use_utf8_output
from .plan import SPLIT_NAMES
from .schema import HARD_MINIMAL, HARD_RESTYLED, ROW_KEYS, squash, text_key
from .taxonomy import LABELS, SUBTYPE_BY_KEY, SUBTYPES

META_REQUIRED: dict[str, type] = {"relation": str, "intent": list, "register_from": str, "register_to": str}
MAX_SHOWN = 20  # 종류마다 화면에 보여 줄 오류 수


@dataclass
class Report:
    errors: list[tuple[str, str]] = field(default_factory=list)  # (종류, 설명)
    warnings: list[str] = field(default_factory=list)
    stats: dict[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.errors

    def error(self, kind: str, message: str) -> None:
        self.errors.append((kind, message))

    def kinds(self) -> Counter[str]:
        return Counter(kind for kind, _ in self.errors)


def read_jsonl(path: Path, report: Report) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with Path(path).open(encoding="utf-8") as f:
        for number, line in enumerate(f, start=1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as exc:
                report.error("json", f"{number}번째 줄을 읽을 수 없습니다: {exc.msg}")
                continue
            if not isinstance(row, dict):
                report.error("json", f"{number}번째 줄이 객체가 아닙니다")
                continue
            rows.append(row)
    return rows


def _check_shape(row: dict[str, Any], where: str, report: Report) -> bool:
    """모양이 맞아 뒤 검사를 해도 되는가."""
    missing = [k for k in ROW_KEYS if k not in row]
    extra = [k for k in row if k not in ROW_KEYS]
    if missing or extra:
        report.error("schema", f"{where}: 빠진 키 {missing}, 모르는 키 {extra}")
        return False
    ok = True
    for key in ("pair_id", "group_id", "source", "original", "rewritten", "split"):
        if not isinstance(row[key], str) or not row[key].strip():
            report.error("schema", f"{where}: {key}는 비어 있지 않은 문자열이어야 합니다")
            ok = False
    if not isinstance(row["human_verified"], bool):
        report.error("schema", f"{where}: human_verified는 true/false여야 합니다")
        ok = False
    labels = row["labels"]
    if (
        not isinstance(labels, dict)
        or set(labels) != set(LABELS)
        or not all(isinstance(v, bool) for v in labels.values())
    ):
        report.error("schema", f"{where}: labels는 {list(LABELS)}의 true/false여야 합니다")
        ok = False
    meta = row["meta"]
    if not isinstance(meta, dict):
        report.error("schema", f"{where}: meta는 객체여야 합니다")
        return False
    for key, kind in META_REQUIRED.items():
        if not isinstance(meta.get(key), kind) or not meta.get(key):
            report.error("schema", f"{where}: meta.{key}가 없거나 종류가 다릅니다")
            ok = False
    if isinstance(meta.get("intent"), list) and not all(isinstance(x, str) for x in meta["intent"]):
        report.error("schema", f"{where}: meta.intent는 문자열 목록이어야 합니다")
        ok = False
    if row["source"] != "observed" and not isinstance(meta.get("template_id"), str):
        report.error("schema", f"{where}: 만든 데이터에는 meta.template_id가 있어야 합니다")
        ok = False
    corruption = row["corruption"]
    if corruption is not None and (
        not isinstance(corruption, dict)
        or set(corruption) != {"type", "subtype"}
        or not all(isinstance(v, str) for v in corruption.values())
    ):
        report.error("schema", f"{where}: corruption은 null이거나 type·subtype을 가진 객체여야 합니다")
        ok = False
    return ok


def _check_labels(row: dict[str, Any], where: str, report: Report) -> None:
    labels, corruption = row["labels"], row["corruption"]
    on = [name for name in LABELS if labels[name]]
    hard = row["meta"].get("hard")
    if corruption is None:
        if on:
            report.error("labels", f"{where}: corruption이 null인데 라벨이 켜져 있습니다 {on}")
        if hard not in (None, HARD_RESTYLED):
            report.error("labels", f"{where}: 정상 쌍의 meta.hard가 {hard!r}입니다")
        return
    subtype = SUBTYPE_BY_KEY.get(corruption["subtype"])
    if subtype is None:
        report.error("labels", f"{where}: 모르는 종류 {corruption['subtype']!r}")
        return
    if corruption["type"] != subtype.label:
        report.error(
            "labels", f"{where}: {subtype.key}의 type은 {subtype.label}인데 {corruption['type']!r}입니다"
        )
    if not labels[subtype.label]:
        report.error("labels", f"{where}: {subtype.key}인데 {subtype.label}이 꺼져 있습니다")
    stray = [name for name in on if name != subtype.label and name not in subtype.extra_labels]
    if stray:
        report.error("labels", f"{where}: {subtype.key}에 붙을 수 없는 라벨이 켜져 있습니다 {stray}")
    if hard not in (None, HARD_MINIMAL):
        report.error("labels", f"{where}: 위반 쌍의 meta.hard가 {hard!r}입니다")
    if hard == HARD_MINIMAL and not subtype.minimal_edit_ok:
        report.error("labels", f"{where}: {subtype.key}는 '거의 같게'로 만드는 종류가 아닙니다")
    if squash(row["original"]) == squash(row["rewritten"]):
        report.error("identical", f"{where}: 위반 쌍인데 원문과 고친 문장이 같습니다")


def validate_rows(rows: list[dict[str, Any]], *, eval_originals: list[str] | None = None) -> Report:
    report = Report()
    _validate(rows, report, eval_originals)
    return report


def _validate(rows: list[dict[str, Any]], report: Report, eval_originals: list[str] | None) -> None:
    good: list[dict[str, Any]] = []
    pair_ids: Counter[str] = Counter()
    for number, row in enumerate(rows, start=1):
        where = str(row.get("pair_id") or f"{number}번째 줄")
        if not _check_shape(row, where, report):
            continue
        pair_ids[row["pair_id"]] += 1
        if not row["pair_id"].startswith(row["group_id"] + "-"):
            report.error("ids", f"{where}: pair_id가 group_id({row['group_id']})로 시작하지 않습니다")
        if row["split"] not in SPLIT_NAMES:
            report.error("split", f"{where}: 모르는 묶음 {row['split']!r}")
        _check_labels(row, where, report)
        good.append(row)
    for pair_id, count in pair_ids.items():
        if count > 1:
            report.error("ids", f"{pair_id}: pair_id가 {count}번 나옵니다")

    # ---- 묶음: 같은 초안은 한 묶음에만, 같은 초안의 쌍은 원문이 같다
    by_group: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in good:
        by_group[row["group_id"]].append(row)
    for group_id, members in by_group.items():
        splits = sorted({m["split"] for m in members})
        if len(splits) > 1:
            report.error("group_split", f"{group_id}: 같은 초안이 여러 묶음에 있습니다 {splits}")
        if len({squash(m["original"]) for m in members}) > 1:
            report.error("group", f"{group_id}: 같은 group_id인데 원문이 다릅니다")
        if len({m["meta"].get("template_id") for m in members}) > 1:
            report.error("group", f"{group_id}: 같은 group_id인데 상황 틀이 다릅니다")
        if not any(m["corruption"] is None for m in members):
            report.error("group", f"{group_id}: 정상 쌍이 없습니다")

    # ---- 상황 틀: 한 묶음에만
    template_splits: dict[str, set[str]] = defaultdict(set)
    for row in good:
        template = row["meta"].get("template_id")
        if template:
            template_splits[template].add(row["split"])
    for template, splits_seen in sorted(template_splits.items()):
        if len(splits_seen) > 1:
            report.error("template_split", f"상황 틀 {template}이 여러 묶음에 있습니다 {sorted(splits_seen)}")

    # ---- 겹침: 같은 초안이 다른 group_id로, 같은 쌍이 두 번
    original_groups: dict[str, set[str]] = defaultdict(set)
    pair_seen: dict[tuple[str, str], str] = {}
    for row in good:
        key = text_key(row["original"])
        original_groups[key].add(row["group_id"])
        pair_key = (key, text_key(row["rewritten"]))
        first = pair_seen.setdefault(pair_key, row["pair_id"])
        if first != row["pair_id"]:
            report.error("duplicate", f"{row['pair_id']}: {first}와 원문·고친 문장이 같습니다")
    for groups in original_groups.values():
        if len(groups) > 1:
            names = sorted(groups)
            splits_seen = sorted({by_group[g][0]["split"] for g in names})
            kind = "leak" if len(splits_seen) > 1 else "duplicate"
            report.error(kind, f"같은 초안이 여러 group_id에 있습니다 {names[:5]} (묶음 {splits_seen})")

    # ---- 평가 사례와 겹침
    if eval_originals is not None:
        keys = eval_keys(eval_originals)
        for group_id, members in by_group.items():
            mine = text_key(members[0]["original"])
            if any(key == mine or key in mine for key in keys):
                report.error("eval_overlap", f"{group_id}: 원문이 평가 사례의 원문과 겹칩니다")

    report.stats = _stats(good, by_group, template_splits)
    sources = report.stats["sources"]
    fake = sum(count for name, count in sources.items() if name.startswith("fake"))
    if fake:
        report.warnings.append(
            f"가짜 프로바이더가 만든 줄이 {fake}개 있습니다. 파이프라인 점검용이고 학습에는 쓰지 않습니다."
        )
    same = sum(1 for r in good if r["corruption"] is None and squash(r["original"]) == squash(r["rewritten"]))
    if same:
        report.warnings.append(f"정상 쌍 {same}개는 원문과 고친 문장이 글자까지 같습니다.")


def _stats(
    rows: list[dict[str, Any]],
    by_group: dict[str, list[dict[str, Any]]],
    template_splits: dict[str, set[str]],
) -> dict[str, Any]:
    splits: dict[str, dict[str, int]] = {}
    for name in SPLIT_NAMES:
        members = [r for r in rows if r["split"] == name]
        if not members:
            continue
        splits[name] = {
            "groups": len({r["group_id"] for r in members}),
            "pairs": len(members),
            "normal": sum(1 for r in members if r["corruption"] is None),
            "violation": sum(1 for r in members if r["corruption"] is not None),
            "templates": sum(1 for seen in template_splits.values() if name in seen),
        }
    subtypes = Counter(r["corruption"]["subtype"] for r in rows if r["corruption"])
    lengths = sorted(max(len(r["original"]), len(r["rewritten"])) for r in rows)
    return {
        "pairs": len(rows),
        "groups": len(by_group),
        "normal": sum(1 for r in rows if r["corruption"] is None),
        "violation": sum(1 for r in rows if r["corruption"] is not None),
        "splits": splits,
        "subtypes": {s.key: subtypes.get(s.key, 0) for s in SUBTYPES},
        "labels": {name: sum(1 for r in rows if r["labels"][name]) for name in LABELS},
        "multi_label": sum(1 for r in rows if sum(r["labels"].values()) > 1),
        "hard": dict(Counter(r["meta"].get("hard") for r in rows if r["meta"].get("hard"))),
        "sources": dict(Counter(r["source"] for r in rows)),
        "human_verified": sum(1 for r in rows if r["human_verified"]),
        "max_chars": lengths[-1] if lengths else 0,
        "median_chars": lengths[len(lengths) // 2] if lengths else 0,
    }


def format_report(report: Report) -> str:
    s = report.stats
    lines: list[str] = []
    if s:
        lines.append(f"쌍 {s['pairs']}개 / 초안 {s['groups']}개 (정상 {s['normal']}, 위반 {s['violation']})")
        for name, row in s["splits"].items():
            lines.append(
                f"  {name:<10} 초안 {row['groups']:>5} · 쌍 {row['pairs']:>6} "
                f"(정상 {row['normal']}, 위반 {row['violation']}) · 상황 틀 {row['templates']}"
            )
        lines.append("종류별 위반 쌍:")
        for key, count in s["subtypes"].items():
            lines.append(f"  {SUBTYPE_BY_KEY[key].label:<19} {key:<24} {count:>6}")
        label_text = ", ".join(f"{k} {v}" for k, v in s["labels"].items())
        lines.append(f"라벨별 켜진 쌍: {label_text} (라벨 둘 이상 {s['multi_label']})")
        lines.append(f"어려운 예: {s['hard'] or '없음'}")
        lines.append(f"출처: {s['sources']} · 사람이 확인한 쌍 {s['human_verified']}")
        lines.append(
            f"글자 수(원문·고친 문장 중 긴 쪽): 가운데값 {s['median_chars']}, 가장 긴 것 {s['max_chars']}"
        )
    for warning in report.warnings:
        lines.append(f"주의: {warning}")
    if report.errors:
        lines.append(f"오류 {len(report.errors)}건:")
        shown: Counter[str] = Counter()
        for kind, message in report.errors:
            shown[kind] += 1
            if shown[kind] <= MAX_SHOWN:
                lines.append(f"  [{kind}] {message}")
        for kind, count in report.kinds().items():
            if count > MAX_SHOWN:
                lines.append(f"  [{kind}] … 외 {count - MAX_SHOWN}건")
        lines.append("검사 실패")
    else:
        lines.append("검사 통과")
    return "\n".join(lines)


def validate_file(path: Path, *, eval_cases: Path | None) -> Report:
    report = Report()
    rows = read_jsonl(path, report)
    originals = load_eval_originals(eval_cases) if eval_cases is not None else None
    _validate(rows, report, originals)
    if not rows:
        report.error("empty", "줄이 하나도 없습니다")
    return report


def main(argv: list[str] | None = None) -> int:
    use_utf8_output()
    parser = argparse.ArgumentParser(prog="data.generate.validate", description="생성된 JSONL을 검사한다")
    parser.add_argument("path", type=Path)
    parser.add_argument(
        "--eval-cases", type=Path, default=None, help="평가 사례 CSV (기본: evals/eval_cases.csv)"
    )
    parser.add_argument("--no-eval-check", action="store_true", help="평가 사례와 겹치는지 보지 않는다")
    args = parser.parse_args(argv)

    if not args.path.is_file():
        print(f"파일이 없습니다: {args.path}", file=sys.stderr)
        return 2
    eval_cases: Path | None = None
    if not args.no_eval_check:
        eval_cases = args.eval_cases or DEFAULT_EVAL_CASES
        if not eval_cases.is_file():
            print(
                f"평가 사례 파일이 없습니다: {eval_cases}\n"
                "--eval-cases로 경로를 주거나, 겹침 검사를 건너뛰려면 --no-eval-check를 붙입니다.",
                file=sys.stderr,
            )
            return 2
    report = validate_file(args.path, eval_cases=eval_cases)
    print(format_report(report))
    return 0 if report.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
