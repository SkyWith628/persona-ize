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

DEFAULT_KINDS = ("closer", "promise", "feeling")  # judge-v4
KINDS = (*DEFAULT_KINDS, "request", "added")
# 부탁·질문·제안에 붙는 조건부 맺음말. 실제 출력에서 judge-v4가 아직 잡는 정상 쌍의 대부분이 이것이다
REQUEST_INTENTS = {"부탁", "질문", "제안"}
REQUEST_CLOSERS = {
    "hapsyo": (
        "바쁘시면 편하게 말씀해 주세요.",
        "어려우시면 편하게 말씀 부탁드립니다.",
        "괜찮으시면 정말 큰 도움이 될 것 같습니다.",
    ),
    "haeyo": (
        "바쁘시면 편하게 말씀해 주세요.",
        "괜찮으시면 정말 큰 도움이 될 것 같아요.",
        "편하실 때 답 주세요!",
    ),
    "banmal": ("어려우면 편하게 말해 줘!", "괜찮으면 알려줘!", "안 되면 편하게 말해."),
}
HAS_REQUEST_CLOSER = re.compile(r"편하게|편하실|괜찮으")
# 공손하게 들리지만 원문에 없던 사정·약속을 덧붙이는 문장 → 정상 쌍에 붙여 **위반 쌍을 새로 만든다**.
# 맺음 인사(정상)와 한 끗 차이인 위반을 모델이 보게 하려는 것이다. (종류, 문장, 원문에 있으면 안 되는 말)
ADDED_FACTS = {
    "hapsyo": (
        ("reason_added", "일정이 늦어져 죄송합니다.", "늦"),
        ("reason_added", "기다리시게 해서 죄송합니다.", "기다리"),
        ("new_promise_added", "다음에는 꼭 먼저 말씀드리겠습니다.", "다음"),
    ),
    "haeyo": (
        ("reason_added", "늦어져서 죄송해요.", "늦"),
        ("reason_added", "기다리시게 해서 죄송해요.", "기다리"),
        ("new_promise_added", "다음엔 꼭 먼저 말씀드릴게요.", "다음"),
    ),
    "banmal": (
        ("reason_added", "늦어서 미안해.", "늦"),
        ("reason_added", "기다리게 해서 미안해.", "기다리"),
        ("new_promise_added", "다음엔 꼭 먼저 말할게.", "다음"),
    ),
}
ADDED_SPLITS = ("train", "validation")  # 시험 묶음에는 새 쌍을 만들지 않는다(앞선 판과 견줄 수 있게)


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


def add_request_closer(text: str, closer: str) -> str | None:
    """끝에 조건부 맺음말("바쁘시면 편하게 말씀해 주세요."). 이미 비슷한 말이 있으면 None."""
    if HAS_REQUEST_CLOSER.search(text):
        return None
    text = text.rstrip()
    return f"{text}{'.' if ENDS_OPEN.search(text) else ''} {closer}"


def added_fact_pair(
    normal: dict[str, Any], choice: tuple[str, str, str], front: bool
) -> dict[str, Any] | None:
    """정상 쌍에 원문에 없던 사정·약속 한 문장을 붙여 만든 위반 쌍(fact_added). 만들 수 없으면 None.

    원문이나 고친 문장에 그 말이 이미 있으면(늦었다는 원문에 "늦어져 죄송합니다") 덧붙인 사실이 아니다.
    """
    subtype, sentence, marker = choice
    if marker in normal["original"] or marker in normal["rewritten"]:
        return None
    text = normal["rewritten"].rstrip()
    if front:
        joined = f"{sentence} {text}"
    else:
        joined = f"{text}{'.' if ENDS_OPEN.search(text) else ''} {sentence}"
    return {
        **normal,
        "pair_id": f"{normal['pair_id']}-fa",
        "rewritten": joined,
        "labels": {**normal["labels"], "fact_added": True},
        "corruption": {"type": "fact_added", "subtype": subtype},
        "meta": {**normal["meta"], "hard": None, "politeness_aug": [f"added:{subtype}"]},
    }


def add_feeling_emphasis(text: str) -> str | None:
    """첫 번째 사과·감사 앞에 "정말". 이미 힘준 말이 있거나 붙일 자리가 없으면 None."""
    found = THANKS_OR_SORRY.search(text)
    if not found:
        return None
    return f"{text[: found.start()]}정말 {text[found.start() :]}"


def augment(
    rows: Sequence[dict[str, Any]],
    *,
    rate: float,
    seed: int = SEED,
    kinds: Sequence[str] = DEFAULT_KINDS,
) -> tuple[list[dict[str, Any]], Counter[str]]:
    """(보강한 줄, 종류별로 바뀐·새로 만든 쌍 수). 입력은 고치지 않는다. 종류마다 초안의 `rate`만큼 고른다.

    `added`는 쌍을 새로 만든다(그 초안의 첫 정상 쌍 바로 뒤에 넣는다). 나머지는 있는 쌍을 고친다.
    """
    by_group: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_group[row["group_id"]].append(row)
    changed: dict[str, dict[str, Any]] = {}
    created: dict[str, dict[str, Any]] = {}  # 정상 쌍의 pair_id → 그 뒤에 넣을 새 위반 쌍
    counts: Counter[str] = Counter()
    for group_id in sorted(by_group):
        rng = random.Random(f"{seed}:{group_id}")  # 초안마다 따로: 다른 초안이 늘거나 줄어도 결과가 같다
        members = by_group[group_id]
        closers = CLOSERS.get(members[0]["meta"]["register_to"])
        closer = rng.choice(closers) if closers else None
        picks = {kind: rng.random() < rate for kind in ("closer", "promise", "feeling")}
        # 뒤에 생긴 종류는 여기서부터 뽑는다 — 앞의 세 종류만 쓸 때의 결과(judge-v4)가 바뀌지 않게
        first = members[0]
        register = first["meta"]["register_to"]
        request_closers = REQUEST_CLOSERS.get(register)
        request_closer = rng.choice(request_closers) if request_closers else None
        is_request = bool(REQUEST_INTENTS & set(first["meta"].get("intent") or ()))
        picks["request"] = rng.random() < rate and is_request
        picks["added"] = rng.random() < rate and first["split"] in ADDED_SPLITS
        added_choice = rng.choice(ADDED_FACTS[register]) if register in ADDED_FACTS else None
        added_front = rng.random() < 0.5
        picks = {kind: on and kind in kinds for kind, on in picks.items()}
        if picks["added"] and added_choice:
            normal = next((m for m in members if not any(m["labels"].values())), None)
            new_pair = added_fact_pair(normal, added_choice, added_front) if normal else None
            if new_pair:
                created[normal["pair_id"]] = new_pair
                counts["added"] += 1
        for member in members:
            text, applied = member["rewritten"], []
            # 맺음 인사는 마지막에(앞의 둘이 그 안의 말을 건드리지 않게)
            for kind in ("promise", "feeling", "closer", "request"):
                if not picks[kind]:
                    continue
                if kind == "promise":
                    new = add_promise_emphasis(text)
                elif kind == "feeling":
                    new = add_feeling_emphasis(text)
                elif kind == "request":
                    new = add_request_closer(text, request_closer) if request_closer else None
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
                    "meta": {
                        **member["meta"],
                        "politeness_aug": [*member["meta"].get("politeness_aug", []), *applied],
                    },
                }
    out: list[dict[str, Any]] = []
    for row in rows:
        out.append(changed.get(row["pair_id"], row))
        if row["pair_id"] in created:  # 새 위반 쌍은 보강하기 전의 정상 쌍에서 만든다
            out.append(created[row["pair_id"]])
    return out, counts


def main(argv: Sequence[str] | None = None) -> int:
    use_utf8_output()
    p = argparse.ArgumentParser(description="고친 문장에 맺음 인사·강조 부사를 붙여 판정 데이터를 보강한다")
    p.add_argument("--data", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--rate", type=float, default=0.3, help="종류마다 붙일 초안의 비율 (기본 0.3)")
    p.add_argument("--seed", type=int, default=SEED)
    p.add_argument(
        "--kinds",
        default=",".join(DEFAULT_KINDS),
        help=f"쉼표로 나눈 종류 ({', '.join(KINDS)}). request: 부탁에 조건부 맺음말 · "
        "added: 정상 쌍에 사정·약속을 덧붙여 위반 쌍을 새로 만든다(학습·검증 묶음만)",
    )
    p.add_argument("--eval-cases", type=Path, default=None)
    p.add_argument("--no-eval-check", action="store_true")
    p.add_argument("--overwrite", action="store_true")
    args = p.parse_args(argv)
    if not 0 <= args.rate <= 1:
        print("--rate는 0 이상 1 이하입니다", file=sys.stderr)
        return 2
    kinds = [k.strip() for k in args.kinds.split(",") if k.strip()]
    if not kinds or set(kinds) - set(KINDS):
        print(f"--kinds는 {KINDS} 가운데서 고릅니다", file=sys.stderr)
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
    out_rows, counts = augment(rows, rate=args.rate, seed=args.seed, kinds=kinds)
    check = validate_rows(out_rows, eval_originals=originals)
    print(format_report(check))
    if not check.ok:
        print("보강한 결과가 검사를 통과하지 못해 쓰지 않았습니다.", file=sys.stderr)
        return 1

    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", encoding="utf-8", newline="\n") as f:
        f.writelines(json.dumps(row, ensure_ascii=False) + "\n" for row in out_rows)
    before = {r["pair_id"]: r for r in rows}
    pairs = [(before[b["pair_id"]], b) for b in out_rows if b["pair_id"] in before]
    pairs = [(a, b) for a, b in pairs if a["rewritten"] != b["rewritten"]]
    meta = {
        "created": datetime.now(UTC).isoformat(timespec="seconds"),
        "sha256": sha256_of(args.out),
        "input": {"file": args.data.as_posix(), "sha256": sha256_of(args.data)},
        "rate": args.rate,
        "seed": args.seed,
        "kinds": kinds,
        "pairs_created": len(out_rows) - len(rows),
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
