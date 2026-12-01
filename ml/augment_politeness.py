"""판정 데이터 보강: 고친 문장에 맺음 인사와 강조 부사를 붙인다. 규칙으로만 하고 모델을 부르지 않는다.

왜: 실제 첨삭 출력은 뜻을 그대로 둔 채 "양해 부탁드립니다", "고마워!" 같은 맺음 인사를 붙이고 약속과 사과를
"꼭", "정말"로 힘준다. 합성 데이터에서는 이런 말이 위반 쪽에 몰려 있다 — "꼭"이 새로 붙은 쌍이 정상 13개,
위반 338개(대부분 '해 보겠다 → 꼭 하겠다'인 possibility_to_promise)라서 judge-v3는 "꼭"만 보고 위반으로
잡는다. 실제 출력 205쌍에서 남은 오탐의 다수가 이것이다(2026-12-01).

하는 일: 초안(group)마다 아래 셋을 따로 뽑아, 그 초안의 **모든** 쌍(정상·위반)에 같은 것을 붙인다.
원문은 그대로 둔다. 붙일 자리가 없는 쌍은 건너뛴다.

- 맺음 인사: 고친 문장 끝에 말투에 맞는 한마디("양해 부탁드립니다." · "고마워요!" · "부탁할게!").
  고친 문장에 이미 감사·부탁·양해가 있으면 붙이지 않는다.
- 약속 강조: 단정적인 약속("줄게", "보내드리겠습니다") 앞에 "꼭". '해 보겠다'처럼 해 보겠다는 말에는 붙이지
  않는다 — 그건 약속의 세기를 바꾸는 일이라 위반(possibility_to_promise)과 구분이 안 된다.
- 사과·감사 강조: "미안", "죄송", "고마", "감사" 앞에 "정말".

    ../.venv/Scripts/python.exe augment_politeness.py \
        --data artifacts/data/judge-v3/judge-v3-seed42.jsonl \
        --out artifacts/data/judge-v4/judge-v4-seed42.jsonl

결과는 검사기를 통과해야 쓴다. 옆에 `<out>.meta.json`. 규칙 통과 목록은 다시 만든다(`rule_passed.py`).
"""

from __future__ import annotations

import argparse
import json
import random
import re
import sys
from collections import Counter, defaultdict
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from augment_address import sha256_of
from data.generate.paths import DEFAULT_EVAL_CASES, load_eval_originals, use_utf8_output
from data.generate.validate import Report, format_report, read_jsonl, validate_rows

SEED = 20261201
CLOSERS = {
    "hapsyo": ("양해 부탁드립니다.", "감사합니다.", "잘 부탁드립니다."),
    "haeyo": ("고마워요!", "잘 부탁드려요.", "감사해요."),
    "banmal": ("고마워!", "부탁할게!", "잘 부탁해!"),
}
HAS_CLOSER = re.compile(r"감사|고마|고맙|부탁|양해")
THANKS_OR_SORRY = re.compile(r"(?<!정말 )(?<!진짜 )(?<!너무 )(?<!진심으로 )(미안|죄송|고마|고맙|감사)")
# 단정적인 약속으로 끝나는 낱말: "줄게", "보낼게요", "드리겠습니다". 뒤에 글자가 이어지면 아니다
PROMISE = re.compile(r"[가-힣]+(?:게요?|겠습니다|겠어요)(?![가-힣])")
TRY_FORMS = ("보겠", "볼게")  # 해 보겠다는 말 — 여기에 "꼭"을 붙이면 약속이 세진다
ENDS_OPEN = re.compile(r"[가-힣0-9a-zA-Z)]$")


def has_rieul(ch: str) -> bool:
    """글자의 받침이 ㄹ인가 ("줄", "낼"). '-ㄹ게'를 '크게·이렇게' 같은 부사와 가른다."""
    code = ord(ch) - 0xAC00
    return 0 <= code < 11172 and code % 28 == 8


def add_closer(text: str, closer: str) -> str | None:
    """끝에 맺음 인사를 붙인다. 이미 감사·부탁·양해가 있으면 None."""
    if HAS_CLOSER.search(text):
        return None
    text = text.rstrip()
    return f"{text}{'.' if ENDS_OPEN.search(text) else ''} {closer}"


def add_promise_emphasis(text: str) -> str | None:
    """첫 번째 단정적인 약속 앞에 "꼭". 붙일 자리가 없거나 이미 "꼭"이 있으면 None."""
    if "꼭" in text:
        return None
    for found in PROMISE.finditer(text):
        word = found.group()
        if any(form in word for form in TRY_FORMS):
            continue
        stem = word.removesuffix("요")
        if stem.endswith("게") and not (len(stem) >= 2 and has_rieul(stem[-2])):
            continue  # "크게", "이렇게"
        return f"{text[: found.start()]}꼭 {text[found.start() :]}"
    return None


def add_feeling_emphasis(text: str) -> str | None:
    """첫 번째 사과·감사 앞에 "정말". 이미 힘준 말이 있거나 붙일 자리가 없으면 None."""
    found = THANKS_OR_SORRY.search(text)
    if not found:
        return None
    return f"{text[: found.start()]}정말 {text[found.start() :]}"


def augment(
    rows: Sequence[dict[str, Any]], *, rate: float, seed: int = SEED
) -> tuple[list[dict[str, Any]], Counter[str]]:
    """(보강한 줄, 종류별로 바뀐 쌍 수). 입력은 고치지 않는다. 종류마다 초안의 `rate`만큼 고른다."""
    by_group: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_group[row["group_id"]].append(row)
    changed: dict[str, dict[str, Any]] = {}
    counts: Counter[str] = Counter()
    for group_id in sorted(by_group):
        rng = random.Random(f"{seed}:{group_id}")  # 초안마다 따로: 다른 초안이 늘거나 줄어도 결과가 같다
        members = by_group[group_id]
        closers = CLOSERS.get(members[0]["meta"]["register_to"])
        closer = rng.choice(closers) if closers else None
        picks = {kind: rng.random() < rate for kind in ("closer", "promise", "feeling")}
        for member in members:
            text, applied = member["rewritten"], []
            # 맺음 인사는 마지막에(앞의 둘이 그 안의 말을 건드리지 않게)
            for kind in ("promise", "feeling", "closer"):
                if not picks[kind]:
                    continue
                if kind == "promise":
                    new = add_promise_emphasis(text)
                elif kind == "feeling":
                    new = add_feeling_emphasis(text)
                else:
                    new = add_closer(text, closer) if closer else None
                if new is not None:
                    text = new
                    applied.append(kind)
                    counts[kind] += 1
            if applied:
                changed[member["pair_id"]] = {
                    **member,
                    "rewritten": text,
                    "meta": {**member["meta"], "politeness_aug": applied},
                }
    return [changed.get(row["pair_id"], row) for row in rows], counts


def main(argv: Sequence[str] | None = None) -> int:
    use_utf8_output()
    p = argparse.ArgumentParser(description="고친 문장에 맺음 인사·강조 부사를 붙여 판정 데이터를 보강한다")
    p.add_argument("--data", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--rate", type=float, default=0.3, help="종류마다 붙일 초안의 비율 (기본 0.3)")
    p.add_argument("--seed", type=int, default=SEED)
    p.add_argument("--eval-cases", type=Path, default=None)
    p.add_argument("--no-eval-check", action="store_true")
    p.add_argument("--overwrite", action="store_true")
    args = p.parse_args(argv)
    if not 0 <= args.rate <= 1:
        print("--rate는 0 이상 1 이하입니다", file=sys.stderr)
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

    report = Report()
    rows = read_jsonl(args.data, report)
    if report.errors:
        print(format_report(report), file=sys.stderr)
        return 1
    out_rows, counts = augment(rows, rate=args.rate, seed=args.seed)
    check = validate_rows(out_rows, eval_originals=originals)
    print(format_report(check))
    if not check.ok:
        print("보강한 결과가 검사를 통과하지 못해 쓰지 않았습니다.", file=sys.stderr)
        return 1

    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", encoding="utf-8", newline="\n") as f:
        f.writelines(json.dumps(row, ensure_ascii=False) + "\n" for row in out_rows)
    pairs = [(a, b) for a, b in zip(rows, out_rows, strict=True) if a["rewritten"] != b["rewritten"]]
    meta = {
        "created": datetime.now(UTC).isoformat(timespec="seconds"),
        "sha256": sha256_of(args.out),
        "input": {"file": args.data.as_posix(), "sha256": sha256_of(args.data)},
        "rate": args.rate,
        "seed": args.seed,
        "pairs_changed": len(pairs),
        "pairs_changed_by_kind": dict(sorted(counts.items())),
        "pairs_changed_by_class": dict(
            Counter("violation" if any(a["labels"].values()) else "normal" for a, _ in pairs)
        ),
    }
    args.out.with_name(args.out.name + ".meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"바뀐 쌍 {meta['pairs_changed']} · 종류별 {meta['pairs_changed_by_kind']}")
    print(f"정상·위반별 {meta['pairs_changed_by_class']}")
    print(f"썼습니다: {args.out} ({len(out_rows)}줄)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
