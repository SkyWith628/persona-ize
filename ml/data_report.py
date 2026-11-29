"""생성 결과 점검: 만든 쌍을 학습에 쓰기 전에 두 가지를 센다. 모델 호출 없음.

    서로 닮은 초안   같은 상황 틀에서 나온 초안끼리 글자 3-gram 자카드 유사도가 문턱(기본 0.6) 이상인 쌍.
                    묶음 수를 늘리면 상황 틀 하나에 초안이 수십 개 몰린다. 초안이 서로 닮으면 쌍 수만 늘고
                    새로 배우는 것은 없고, 시험 묶음에서는 오탐률의 표본이 실제보다 많아 보인다.
    토큰 길이        `[CLS] 원문 [SEP] 고친 문장 [SEP]`의 토큰 수 분포와 상한(기본 256)을 넘는 쌍 수.
                    넘는 쌍은 판정 모델이 자르지 않고 "판정하지 않음"으로 둔다. `--tokenizer`를 줄 때만 센다
                    (transformers가 필요해 컨테이너에서 돈다).

실행:
    # 닮은 초안만 (호스트, 저장소 맨 위에서)
    .venv/Scripts/python.exe ml/data_report.py --data artifacts/data/datagen-v2/synthetic-v2-seed42.jsonl
    # 토큰 길이까지 (컨테이너)
    docker compose -f ml/docker-compose.yml run --rm train python data_report.py \\
      --data artifacts/data/datagen-v2/synthetic-v2-seed42.jsonl \\
      --tokenizer artifacts/runs/intermediate-v1/skt__A.X-Encoder-base/model

결과는 데이터 파일 옆 `<이름>.report.json`. 닮은 초안 쌍은 유사도가 높은 것부터 몇 개를 글과 함께 적는다.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections import Counter, defaultdict
from collections.abc import Sequence
from itertools import combinations
from typing import Any

from common import ML_ROOT
from judges.data import file_sha256, load_pairs
from train_intermediate import utc_now, write_json_atomic

DEFAULT_SIMILARITY = 0.6
DEFAULT_MAX_LEN = 256
_SPACES = re.compile(r"\s+")


def trigrams(text: str) -> frozenset[str]:
    """공백을 뺀 글자 3-gram. 띄어쓰기만 다른 초안을 같은 것으로 본다."""
    squashed = _SPACES.sub("", text)
    if len(squashed) < 3:
        return frozenset({squashed}) if squashed else frozenset()
    return frozenset(squashed[i : i + 3] for i in range(len(squashed) - 2))


def jaccard(a: frozenset[str], b: frozenset[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def drafts_of(rows: Sequence[dict[str, Any]]) -> list[dict[str, str]]:
    """묶음(초안)마다 한 줄: group_id, 묶음, 상황 틀, 초안."""
    seen: dict[str, dict[str, str]] = {}
    for row in rows:
        seen.setdefault(
            row["group_id"],
            {
                "group_id": row["group_id"],
                "split": row["split"],
                "template_id": (row.get("meta") or {}).get("template_id") or "",
                "text": row["original"],
            },
        )
    return list(seen.values())


def near_duplicates(drafts: Sequence[dict[str, str]], threshold: float) -> list[dict[str, Any]]:
    """같은 상황 틀 안에서 유사도가 문턱 이상인 초안 쌍. 유사도가 높은 것부터."""
    by_template: dict[str, list[dict[str, str]]] = defaultdict(list)
    for draft in drafts:
        by_template[draft["template_id"]].append(draft)
    found = []
    for template_id, items in by_template.items():
        grams = [trigrams(d["text"]) for d in items]
        for i, j in combinations(range(len(items)), 2):
            score = jaccard(grams[i], grams[j])
            if score >= threshold:
                found.append(
                    {
                        "similarity": round(score, 3),
                        "template_id": template_id,
                        "a": items[i]["group_id"],
                        "b": items[j]["group_id"],
                    }
                )
    return sorted(found, key=lambda f: (-f["similarity"], f["a"], f["b"]))


def duplicate_summary(drafts: Sequence[dict[str, str]], pairs: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """묶음별·상황 틀별로 닮은 쌍에 걸린 초안이 얼마나 되는가."""
    split_of = {d["group_id"]: d["split"] for d in drafts}
    involved: dict[str, set[str]] = defaultdict(set)
    per_template: Counter[str] = Counter()
    for pair in pairs:
        for group_id in (pair["a"], pair["b"]):
            involved[split_of[group_id]].add(group_id)
        per_template[pair["template_id"]] += 1
    totals = Counter(d["split"] for d in drafts)
    return {
        "pairs": len(pairs),
        "drafts_involved_by_split": {
            name: {"involved": len(involved[name]), "total": totals[name]} for name in sorted(totals)
        },
        "pairs_by_template": dict(per_template.most_common()),
    }


def quantiles(values: Sequence[int]) -> dict[str, int]:
    """최솟값·중앙값·90%·99%·최댓값 (가장 가까운 순위)."""
    if not values:
        return {}
    ordered = sorted(values)

    def at(q: float) -> int:
        return ordered[min(len(ordered) - 1, max(0, math.ceil(q * len(ordered)) - 1))]

    return {"min": ordered[0], "p50": at(0.5), "p90": at(0.9), "p99": at(0.99), "max": ordered[-1]}


def length_summary(lengths: Sequence[int], pair_ids: Sequence[str], max_len: int) -> dict[str, Any]:
    over = [pid for pid, n in zip(pair_ids, lengths, strict=True) if n > max_len]
    return {"max_len": max_len, **quantiles(lengths), "over_max": len(over), "over_max_ids": over[:20]}


def token_lengths(rows: Sequence[dict[str, Any]], tokenizer_path: str) -> list[int]:
    from transformers import AutoTokenizer

    path = ML_ROOT / tokenizer_path
    tokenizer = AutoTokenizer.from_pretrained(path if path.exists() else tokenizer_path)
    enc = tokenizer([r["original"] for r in rows], [r["rewritten"] for r in rows])
    return [len(ids) for ids in enc["input_ids"]]


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="생성한 쌍의 닮은 초안과 토큰 길이를 센다 (모델 호출 없음)")
    p.add_argument("--data", required=True, help="판정 데이터 JSONL (ml/ 기준)")
    p.add_argument(
        "--similarity", type=float, default=DEFAULT_SIMILARITY, help="닮았다고 볼 유사도 (기본 0.6)"
    )
    p.add_argument(
        "--tokenizer", help="토큰 길이를 셀 토크나이저 (ml/ 기준 폴더 또는 모델 이름). 없으면 건너뛴다"
    )
    p.add_argument("--max-len", type=int, default=DEFAULT_MAX_LEN)
    p.add_argument("--show", type=int, default=10, help="글과 함께 보여 줄 닮은 쌍의 수")
    return p


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(sys.argv[1:] if argv is None else argv)
    data_path = ML_ROOT / args.data
    rows = load_pairs(data_path)
    drafts = drafts_of(rows)
    pairs = near_duplicates(drafts, args.similarity)
    text_of = {d["group_id"]: d["text"] for d in drafts}
    report: dict[str, Any] = {
        "data": {
            "file": args.data,
            "sha256": file_sha256(data_path),
            "pairs": len(rows),
            "drafts": len(drafts),
        },
        "draft_chars": quantiles([len(d["text"]) for d in drafts]),
        "similar_drafts": {
            "threshold": args.similarity,
            **duplicate_summary(drafts, pairs),
            "examples": [
                {**p, "a_text": text_of[p["a"]], "b_text": text_of[p["b"]]} for p in pairs[: args.show]
            ],
        },
        "token_length": None,
        "updated_iso": utc_now(),
    }
    if args.tokenizer:
        lengths = token_lengths(rows, args.tokenizer)
        report["token_length"] = {
            "tokenizer": args.tokenizer,
            **length_summary(lengths, [r["pair_id"] for r in rows], args.max_len),
        }
    out = data_path.with_name(f"{data_path.stem}.report.json")
    write_json_atomic(out, report)
    print(json.dumps(report, ensure_ascii=False, indent=1), flush=True)
    print(f"\n→ {out}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
