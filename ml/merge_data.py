"""판정 데이터 합치기: 따로 만든 파일들에서 묶음(split)을 골라 한 파일로 만들고 다시 검사한다.

학습 묶음(datagen-v3)과 평가 묶음(datagen-v2)은 프롬프트가 달라 파일이 따로다. `train.py`와
`evaluate.py`는 파일 하나를 읽으므로 여기서 합친다. 합친 것이 검사기(`data.generate.validate`)를
통과하지 못하면 쓰지 않는다 — 같은 초안이나 같은 상황 틀이 학습과 평가 양쪽에 있으면 거기서 걸린다.

실행 (ml/ 에서, 표준 라이브러리만 쓰므로 호스트에서 돈다. 모델 호출 없음):
    ../.venv/Scripts/python.exe merge_data.py \
        --take artifacts/data/datagen-v3/synthetic-v3-seed42.jsonl:train \
        --take artifacts/data/datagen-v2/synthetic-v2-seed42.jsonl:validation,test \
        --out artifacts/data/judge-v2/judge-v2-seed42.jsonl

결과 옆에 `<out>.meta.json`(입력 파일의 해시와 고른 묶음, 묶음별 줄 수)을 쓴다. 규칙 통과 목록은 데이터
파일의 해시에 묶여 있으므로 합친 파일로 `rule_passed.py`를 다시 돌린다.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from data.generate.paths import DEFAULT_EVAL_CASES, load_eval_originals, use_utf8_output
from data.generate.plan import SPLIT_NAMES
from data.generate.validate import Report, format_report, read_jsonl, validate_rows


@dataclass(frozen=True)
class Take:
    path: Path
    splits: tuple[str, ...]


def parse_take(text: str) -> Take:
    """`경로:묶음[,묶음]`. Windows 경로의 드라이브 글자(C:)가 있어 마지막 콜론에서 자른다."""
    path, sep, names = text.rpartition(":")
    splits = tuple(name.strip() for name in names.split(",") if name.strip())
    if not sep or not path or not splits:
        raise ValueError(f"--take는 '경로:묶음[,묶음]' 꼴입니다: {text!r}")
    unknown = [name for name in splits if name not in SPLIT_NAMES]
    if unknown:
        raise ValueError(f"모르는 묶음 {unknown} (가능한 값: {list(SPLIT_NAMES)})")
    return Take(Path(path), splits)


def sha256_of(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def merge(takes: Sequence[Take]) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[str]]:
    """(합친 줄, 입력별 기록, 문제). 묶음 하나는 한 파일에서만 온다."""
    rows: list[dict[str, Any]] = []
    inputs: list[dict[str, Any]] = []
    problems: list[str] = []
    owner: dict[str, Path] = {}
    for take in takes:
        for name in take.splits:
            if name in owner:
                problems.append(f"묶음 {name}을 두 파일에서 가져옵니다: {owner[name]}, {take.path}")
            owner[name] = take.path
        if not take.path.is_file():
            problems.append(f"파일이 없습니다: {take.path}")
            continue
        report = Report()
        picked = [r for r in read_jsonl(take.path, report) if r.get("split") in take.splits]
        problems.extend(f"{take.path}: {message}" for _, message in report.errors)
        counts = Counter(r["split"] for r in picked)
        for name in take.splits:
            if not counts[name]:
                problems.append(f"{take.path}에 묶음 {name}의 줄이 없습니다")
        rows.extend(picked)
        inputs.append(
            {
                "file": take.path.as_posix(),
                "sha256": sha256_of(take.path),
                "splits": list(take.splits),
                "rows": {name: counts[name] for name in take.splits},
            }
        )
    return rows, inputs, problems


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="판정 데이터 파일들에서 묶음을 골라 하나로 합친다")
    p.add_argument("--take", action="append", required=True, metavar="경로:묶음[,묶음]")
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--eval-cases", type=Path, default=None, help="평가 사례 CSV (기본: evals/eval_cases.csv)")
    p.add_argument("--no-eval-check", action="store_true", help="평가 사례와 겹치는지 보지 않는다")
    p.add_argument("--overwrite", action="store_true", help="--out이 이미 있어도 쓴다")
    return p


def main(argv: Sequence[str] | None = None) -> int:
    use_utf8_output()
    args = build_parser().parse_args(argv)
    try:
        takes = [parse_take(text) for text in args.take]
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 2
    if args.out.exists() and not args.overwrite:
        print(f"이미 있습니다: {args.out} (덮어쓰려면 --overwrite)", file=sys.stderr)
        return 2
    originals = None
    if not args.no_eval_check:
        eval_cases = args.eval_cases or DEFAULT_EVAL_CASES
        if not eval_cases.is_file():
            print(
                f"평가 사례 파일이 없습니다: {eval_cases} (--eval-cases 또는 --no-eval-check)",
                file=sys.stderr,
            )
            return 2
        originals = load_eval_originals(eval_cases)

    rows, inputs, problems = merge(takes)
    if problems:
        for problem in problems:
            print(problem, file=sys.stderr)
        return 1
    report = validate_rows(rows, eval_originals=originals)
    print(format_report(report))
    if not report.ok:
        print("합친 결과가 검사를 통과하지 못해 쓰지 않았습니다.", file=sys.stderr)
        return 1

    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", encoding="utf-8", newline="\n") as f:
        f.writelines(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)
    meta = {
        "created": datetime.now(UTC).isoformat(timespec="seconds"),
        "sha256": sha256_of(args.out),
        "rows": dict(Counter(r["split"] for r in rows)),
        "inputs": inputs,
    }
    meta_path = args.out.with_name(args.out.name + ".meta.json")
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"썼습니다: {args.out} ({len(rows)}줄) · {meta_path.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
