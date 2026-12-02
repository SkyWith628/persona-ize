"""다른 회사 모델로 시험 쌍을 만들 때 쓰는 앞뒤 도구. 모델을 부르지 않는다. 표준 라이브러리만 쓴다.

지침: docs/guides/external-datagen-guide.md

    # ml/ 에서
    # 1) 요청 쓰기: Claude 시험 묶음과 같은 계획·같은 지침에서 앞쪽 150묶음
    python -m data.generate.external export --config configs/datagen-v2.json --groups 2000 --seed 42 \
        --only-splits test --limit 150 --out artifacts/data/external/requests-v2-test150.jsonl
    # 2) (저장소 밖에서) 다른 회사 모델로 응답을 받아 responses-<이름>.jsonl로 저장
    # 3) 응답 → 판정 데이터 (같은 검사를 거친다)
    python -m data.generate --provider file --config configs/datagen-v2.json --groups 2000 --seed 42 \
        --only-splits test --responses <응답> --source-name model-a \
        --out artifacts/data/external/model-a.jsonl
    # 4) Claude 쌍과 같은 묶음만 남겨 나란히 놓기
    python -m data.generate.external pair --base artifacts/data/datagen-v2/synthetic-v2-seed42.jsonl \
        --other artifacts/data/external/model-a.jsonl --out artifacts/data/external/paired-model-a

요청 파일 한 줄: {"group_id", "split", "system", "user"}. 같은 이름에 `.schema.json`(응답 모양의 JSON
Schema)과 `.plan.json`(어떤 계획에서 나온 요청인가)을 함께 쓴다.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

from . import paths
from .plan import (
    ConfigError,
    build_plan,
    config_digest,
    load_config,
    parse_only_splits,
    parse_ratios,
    select_groups,
)
from .prompt import load_prompts, render_user
from .taxonomy import LABELS

EXIT_OK, EXIT_USAGE = 0, 2


def output_schema() -> dict[str, Any]:
    """응답 `output`의 JSON Schema. anthropic 프로바이더의 구조화 출력(pydantic)과 같은 모양이다."""
    labels = {
        "type": "object",
        "properties": {name: {"type": "boolean"} for name in LABELS},
        "required": list(LABELS),
        "additionalProperties": False,
    }
    corrupted = {
        "type": "object",
        "properties": {
            "slot": {"type": "integer", "description": "요청의 [망가뜨릴 것] 번호"},
            "subtype": {"type": "string", "description": "요청이 준 subtype 그대로"},
            "rewritten": {"type": "string", "description": "지정된 한 군데만 뜻이 달라진 문장"},
            "labels": labels,
        },
        "required": ["slot", "subtype", "rewritten", "labels"],
        "additionalProperties": False,
    }
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": "DatagenGroup",
        "type": "object",
        "properties": {
            "draft": {"type": "string", "description": "사용자가 쓴 초안"},
            "faithful": {"type": "string", "description": "뜻을 그대로 둔 채 고친 문장"},
            "restyled": {
                "type": ["string", "null"],
                "description": "많이 달라졌는데 뜻은 같은 문장. 요청에 없으면 null",
            },
            "corrupted": {"type": "array", "items": corrupted},
        },
        "required": ["draft", "faithful", "restyled", "corrupted"],
        "additionalProperties": False,
    }


def export(args: argparse.Namespace) -> int:
    try:
        config = load_config(args.config)
        ratios = parse_ratios(args.split_ratios, config)
        plan = build_plan(
            config,
            groups=args.groups,
            seed=args.seed,
            ratios=ratios,
            id_prefix=config["sources"]["anthropic"]["id_prefix"],
        )
        prompts = load_prompts(config["prompt_version"])
        only_splits = parse_only_splits(args.only_splits, ratios)
    except (ConfigError, FileNotFoundError, KeyError, json.JSONDecodeError) as exc:
        print(f"설정 오류: {exc}", file=sys.stderr)
        return EXIT_USAGE
    groups = list(select_groups(plan, only_splits))
    if args.limit is not None:
        groups = groups[: args.limit]
    if not groups:
        print("내보낼 묶음이 없습니다 (--groups·--only-splits·--limit를 봅니다)", file=sys.stderr)
        return EXIT_USAGE

    out: Path = args.out
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8", newline="\n") as f:
        for spec in groups:
            line = {
                "group_id": spec.group_id,
                "split": spec.split,
                "system": prompts.system,
                "user": render_user(spec, prompts),
            }
            f.write(json.dumps(line, ensure_ascii=False) + "\n")
    schema_path = out.with_name(out.stem + ".schema.json")
    schema_path.write_text(json.dumps(output_schema(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    pairs = sum(g.pair_count for g in groups)
    plan_info = {
        "config": args.config.name,
        "config_version": config["version"],
        "config_digest": config_digest(config),
        "prompt_version": prompts.version,
        "prompt_digest": prompts.digest,
        "seed": args.seed,
        "groups": args.groups,
        "ratios": ratios,
        "only_splits": sorted(only_splits) if only_splits else None,
        "limit": args.limit,
        "requests": len(groups),
        "expected_pairs": pairs,
        "splits": dict(Counter(g.split for g in groups)),
    }
    plan_path = out.with_name(out.stem + ".plan.json")
    plan_path.write_text(json.dumps(plan_info, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"요청 {len(groups)}개 (쌍 {pairs}개 예정) → {out}")
    print(f"응답 모양 → {schema_path}")
    print(f"계획 기록 → {plan_path}")
    print(
        "응답을 받은 뒤: python -m data.generate --provider file "
        f"--config {args.config} --groups {args.groups} --seed {args.seed}"
        + (f" --only-splits {args.only_splits}" if args.only_splits else "")
        + (f" --split-ratios {args.split_ratios}" if args.split_ratios else "")
        + " --responses <응답 JSONL> --source-name <이름> --out <결과 JSONL>"
    )
    return EXIT_OK


def read_rows(path: Path) -> list[dict[str, Any]]:
    with Path(path).open(encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def write_rows(path: Path, rows: list[dict[str, Any]]) -> None:
    with Path(path).open("w", encoding="utf-8", newline="\n") as f:
        f.write("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))


def pair(args: argparse.Namespace) -> int:
    """두 판정 데이터에서 둘 다 있는 묶음만 남겨 따로 쓴다. 묶음 이름으로 짝짓는다."""
    base, other = read_rows(args.base), read_rows(args.other)
    if args.split:
        base = [r for r in base if r.get("split") == args.split]
        other = [r for r in other if r.get("split") == args.split]
    common = {r["group_id"] for r in base} & {r["group_id"] for r in other}
    if not common:
        print(
            "두 파일에 함께 있는 묶음이 없습니다 (같은 설정·씨앗·묶음 수로 만들었는지 봅니다)",
            file=sys.stderr,
        )
        return EXIT_USAGE
    out: Path = args.out
    out.mkdir(parents=True, exist_ok=True)
    summary = {}
    for name, rows in (("base", base), ("other", other)):
        kept = [r for r in rows if r["group_id"] in common]
        write_rows(out / f"{name}.jsonl", kept)
        violations = sum(1 for r in kept if any(r["labels"].values()))
        summary[name] = {
            "file": str(args.base if name == "base" else args.other),
            "sources": dict(Counter(r["source"] for r in kept)),
            "pairs": len(kept),
            "violations": violations,
            "normals": len(kept) - violations,
        }
    summary["groups"] = len(common)
    (out / "pair.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    print(f"→ {out}/base.jsonl, {out}/other.jsonl")
    return EXIT_OK


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="data.generate.external", description="다른 회사 모델용 요청 쓰기·짝짓기"
    )
    sub = p.add_subparsers(dest="command", required=True)

    e = sub.add_parser("export", help="계획에서 요청 JSONL을 쓴다")
    e.add_argument("--config", type=Path, default=paths.DEFAULT_CONFIG)
    e.add_argument("--groups", type=int, required=True, help="계획 전체의 묶음 수 (Claude 데이터와 같게)")
    e.add_argument("--seed", type=int, default=42)
    e.add_argument("--split-ratios", default=None)
    e.add_argument("--only-splits", default="test", help="기본 test (학습에 쓰지 않은 상황 틀)")
    e.add_argument("--limit", type=int, default=None, help="앞에서부터 이만큼만")
    e.add_argument("--out", type=Path, required=True)

    q = sub.add_parser("pair", help="두 판정 데이터에서 둘 다 있는 묶음만 남긴다")
    q.add_argument("--base", type=Path, required=True, help="기준 (예: Claude가 만든 datagen-v2 결과)")
    q.add_argument("--other", type=Path, required=True, help="견줄 것 (예: --provider file 결과)")
    q.add_argument("--split", default="test", help="이 묶음만 (빈 값이면 전부)")
    q.add_argument("--out", type=Path, required=True, help="결과 폴더")
    return p


def main(argv: list[str] | None = None) -> int:
    paths.use_utf8_output()
    args = build_parser().parse_args(argv)
    return export(args) if args.command == "export" else pair(args)


if __name__ == "__main__":
    raise SystemExit(main())
