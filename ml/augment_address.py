"""판정 데이터 보강: 고친 문장에 '이름이 든 호칭'을 붙인다. 규칙으로만 하고 모델을 부르지 않는다.

왜: 서비스에서는 상대 설정이 호칭을 준다("지현 팀장님,", "준호야"). 합성 데이터의 호칭에는 이름이 없어서
(팀장님, 담당자님, 또는 없음) judge-v2는 고친 문장에 새 사람 이름이 보이면 위반으로 배웠다 — 실제 첨삭
출력 205쌍 중 과반 시드가 잡은 78쌍이, 새로 붙은 호칭만 떼면 40쌍으로 준다(2026-11-30).

하는 일: 초안(group) 단위로 `--rate`의 비율을 골라, 그 초안의 **모든** 쌍(정상·위반)에 같은 호칭을 붙인다.
정상에만 붙이면 "호칭이 있으면 정상"이 새 지름길이 되므로 위반 쌍에도 똑같이 붙인다. 원문은 그대로 둔다.

- 직함이 있는 상대(팀장님·상무님·담당자님·교수님·선생님): 고친 문장의 첫 직함을 "이름 직함"으로 바꾸고,
  직함이 없으면 맨 앞에 붙인다.
- 호칭이 없는 상대(동료·후배·친구·형제자매·이웃): 고칠 말투가 반말이면 "이름아/야", 아니면
  "이름 씨"를 맨 앞에 붙인다.
- 가족 호칭(엄마·이모)에는 이름을 붙이지 않는다.
- 이름은 묶음(split)마다 다른 목록에서 뽑는다. 학습에서 본 이름을 평가에서 다시 보지 않게 하고,
  평가 사례(evals/eval_cases.csv)의 상대 이름(지현·준호·유진·서연)은 어느 목록에도 넣지 않는다.
- 그 초안의 글에 이미 나오는 이름은 고르지 않는다(제3자와 헷갈리지 않게).

    ../.venv/Scripts/python.exe augment_address.py \
        --data artifacts/data/judge-v2/judge-v2-seed42.jsonl \
        --out artifacts/data/judge-v3/judge-v3-seed42.jsonl

결과는 검사기를 통과해야 쓴다. 옆에 `<out>.meta.json`(입력 해시, 붙인 초안 수). 규칙 통과 목록은 다시 만든다.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import sys
from collections import Counter, defaultdict
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from data.generate.paths import DEFAULT_EVAL_CASES, load_eval_originals, use_utf8_output
from data.generate.validate import Report, format_report, read_jsonl, validate_rows

SEED = 20261130
TITLES = {"팀장": "팀장님", "임원": "상무님", "거래처": "담당자님", "교수": "교수님", "선생님": "선생님"}
NAMED_WITHOUT_TITLE = ("동료", "후배", "친구", "형제자매", "이웃")
TRAIN_NAMES = (
    "민석", "다은", "태윤", "하린", "성민", "예린", "도현", "수아",
    "재영", "은채", "현서", "가윤", "승우", "나연", "정훈", "소윤",
)  # fmt: skip
EVAL_NAMES = ("시우", "채원", "동욱", "혜진", "영민", "보라", "건우", "미소")
NAMES_BY_SPLIT = {"train": TRAIN_NAMES, "validation": EVAL_NAMES, "test": EVAL_NAMES}


def has_final_consonant(word: str) -> bool:
    """마지막 글자에 받침이 있는가 (한글 음절만)."""
    code = ord(word[-1]) - 0xAC00
    return 0 <= code < 11172 and code % 28 != 0


def make_address(relation: str, register_to: str, name: str) -> tuple[str, str | None] | None:
    """(붙일 호칭, 바꿔 넣을 직함 또는 None). 이름을 붙이지 않는 상대면 None."""
    title = TITLES.get(relation)
    if title:
        return f"{name} {title}", title
    if relation in NAMED_WITHOUT_TITLE:
        if register_to == "banmal":
            return name + ("아" if has_final_consonant(name) else "야"), None
        return f"{name} 씨", None
    return None


def apply_address(rewritten: str, address: str, title: str | None, *, comma: bool) -> str:
    """고친 문장에 호칭을 넣는다. 직함이 이미 있으면 첫 번째 것을 '이름 직함'으로 바꾼다."""
    if title and title in rewritten:
        return rewritten.replace(title, address, 1)
    return f"{address}{',' if comma else ''} {rewritten}"


def augment(
    rows: Sequence[dict[str, Any]], *, rate: float, seed: int = SEED
) -> tuple[list[dict[str, Any]], Counter[str]]:
    """(보강한 줄, 묶음별 호칭을 붙인 초안 수). 입력은 고치지 않는다."""
    by_group: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_group[row["group_id"]].append(row)
    changed: dict[str, dict[str, Any]] = {}
    counts: Counter[str] = Counter()
    for group_id in sorted(by_group):
        rng = random.Random(f"{seed}:{group_id}")  # 초안마다 따로: 다른 초안이 늘거나 줄어도 결과가 같다
        members = by_group[group_id]
        first = members[0]
        if rng.random() >= rate:
            continue
        text = first["original"] + "".join(m["rewritten"] for m in members)
        names = [n for n in NAMES_BY_SPLIT.get(first["split"], ()) if n not in text]
        if not names:
            continue
        made = make_address(first["meta"]["relation"], first["meta"]["register_to"], rng.choice(names))
        if made is None:
            continue
        address, title = made
        comma = rng.random() < 0.7
        for member in members:
            new = apply_address(member["rewritten"], address, title, comma=comma)
            changed[member["pair_id"]] = {
                **member,
                "rewritten": new,
                "meta": {**member["meta"], "address_aug": address},
            }
        counts[first["split"]] += 1
    return [changed.get(row["pair_id"], row) for row in rows], counts


def sha256_of(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main(argv: Sequence[str] | None = None) -> int:
    use_utf8_output()
    p = argparse.ArgumentParser(description="고친 문장에 이름이 든 호칭을 붙여 판정 데이터를 보강한다")
    p.add_argument("--data", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--rate", type=float, default=0.5, help="호칭을 붙일 초안의 비율 (기본 0.5)")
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
    groups = Counter(row["split"] for row in {r["group_id"]: r for r in rows}.values())
    meta = {
        "created": datetime.now(UTC).isoformat(timespec="seconds"),
        "sha256": sha256_of(args.out),
        "input": {"file": args.data.as_posix(), "sha256": sha256_of(args.data)},
        "rate": args.rate,
        "seed": args.seed,
        "groups_with_address": {
            name: {"augmented": counts[name], "total": groups[name]} for name in sorted(groups)
        },
        "pairs_changed": sum(
            1 for a, b in zip(rows, out_rows, strict=True) if a["rewritten"] != b["rewritten"]
        ),
    }
    args.out.with_name(args.out.name + ".meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"호칭을 붙인 초안: {meta['groups_with_address']} · 바뀐 쌍 {meta['pairs_changed']}")
    print(f"썼습니다: {args.out} ({len(out_rows)}줄)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
