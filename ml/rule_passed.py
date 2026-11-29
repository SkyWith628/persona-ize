"""규칙 통과 목록: 판정 데이터의 쌍마다 서비스의 검증 규칙을 돌려, 규칙이 통과시킨 pair_id를 적는다.

`evaluate.py --rule-passed`에 넣는 파일을 만든다. 그 목록으로 "지금의 규칙이 놓친 위반을 모델이 잡는
비율"을 잰다 — 규칙이 이미 막는 위반은 모델이 잡아도 새로 얻는 것이 없기 때문이다.

    규칙      서비스가 쓰는 것 그대로: `app.ai.preserve.extract_preserved_items`로 원문의 보존 항목을
              뽑고 `app.ai.validation.validate_output`으로 고친 문장을 대조한다. 따로 다시 짜지 않는다.
    설정      상대 설정(페르소나) 없이 돌린다. 합성 쌍에는 설정이 없다. 서비스에서는 설정된 호칭이
              허용되므로, 고친 문장에만 있는 '이름+호칭'은 여기서 규칙 실패로 센다.
    통과      위반이 하나도 없는 쌍. 정상 쌍도 위반 쌍도 같은 규칙으로 본다.

실행 (저장소 맨 위에서, torch가 필요 없어 호스트에서 돈다. 모델 호출 없음):
    .venv/Scripts/python.exe ml/rule_passed.py --data artifacts/data/datagen-v1/synthetic-v1-seed42.jsonl

결과는 데이터 파일 옆에 둘:
    <이름>.rule-passed.txt    pair_id 한 줄에 하나 (evaluate.py가 읽는다)
    <이름>.rule-passed.json   묶음별·망가뜨린 종류별 건수, 규칙 버전, 데이터 파일 해시

학습 컨테이너(gpu-train)에는 `backend/`가 없어 거기서는 돌지 않는다. 규칙(`VALIDATOR_VERSION`)이나 데이터
파일이 바뀌면 다시 만든다 — 요약의 해시·버전으로 어느 것에서 나온 목록인지 확인한다.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from common import ML_ROOT
from judges.data import file_sha256, is_normal, load_pairs
from train_intermediate import utc_now, write_json_atomic

BACKEND_DIR = ML_ROOT.parent / "backend"
RuleCheck = Callable[[str, str], list[str]]


def _load_backend() -> None:
    if not (BACKEND_DIR / "app" / "ai" / "validation.py").is_file():
        raise SystemExit(
            f"{BACKEND_DIR}에 서비스 코드가 없습니다. 저장소 전체가 보이는 곳(호스트)에서 돌립니다"
        )
    if str(BACKEND_DIR) not in sys.path:
        sys.path.insert(0, str(BACKEND_DIR))


def validator_version() -> str:
    _load_backend()
    from app.domain.titles import VALIDATOR_VERSION

    return str(VALIDATOR_VERSION)


def rule_check(original: str, rewritten: str) -> list[str]:
    """서비스의 검증 규칙이 낸 위반 종류들. 비어 있으면 통과."""
    _load_backend()
    from app.ai.preserve import extract_preserved_items
    from app.ai.validation import validate_output
    from app.domain.rewrite import ModelOutput

    report = validate_output(
        original, ModelOutput(rewritten_text=rewritten), extract_preserved_items(original), None, []
    )
    return [v.check for v in report.violations]


def check_rows(rows: Sequence[dict[str, Any]], check: RuleCheck = rule_check) -> dict[str, list[str]]:
    """pair_id → 위반 종류들 (통과한 쌍은 빈 목록). 순서는 받은 그대로."""
    return {r["pair_id"]: check(r["original"], r["rewritten"]) for r in rows}


def passed_ids(results: dict[str, list[str]]) -> list[str]:
    return [pair_id for pair_id, checks in results.items() if not checks]


def _count() -> dict[str, int]:
    return {"passed": 0, "total": 0}


def summarize(rows: Sequence[dict[str, Any]], results: dict[str, list[str]]) -> dict[str, Any]:
    """묶음별(정상·위반)·망가뜨린 종류별로 규칙이 통과시킨 수, 그리고 규칙이 낸 위반 종류별 쌍 수."""
    by_split: dict[str, dict[str, dict[str, int]]] = {}
    by_type: dict[str, dict[str, int]] = {}
    rule_checks: Counter[str] = Counter()
    for row in rows:
        checks = results[row["pair_id"]]
        kind = "normal" if is_normal(row) else "violation"
        cells = [by_split.setdefault(row["split"], {}).setdefault(kind, _count())]
        corruption = (row.get("corruption") or {}).get("type")
        if corruption:
            cells.append(by_type.setdefault(corruption, _count()))
        for cell in cells:
            cell["total"] += 1
            cell["passed"] += not checks
        rule_checks.update(set(checks))
    return {
        "total": len(rows),
        "passed": len(passed_ids(results)),
        "by_split": {k: by_split[k] for k in sorted(by_split)},
        # 위반인데 규칙을 통과한 것 = 규칙이 놓친 위반. 모델이 잡아야 값이 있는 쌍들이다
        "violations_by_type": {k: by_type[k] for k in sorted(by_type)},
        "pairs_by_rule_check": dict(sorted(rule_checks.items())),
    }


def default_outputs(data_path: Path) -> tuple[Path, Path]:
    return (
        data_path.with_name(f"{data_path.stem}.rule-passed.txt"),
        data_path.with_name(f"{data_path.stem}.rule-passed.json"),
    )


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="규칙을 통과한 pair_id 목록 만들기 (모델 호출 없음)")
    p.add_argument("--data", required=True, help="판정 데이터 JSONL (ml/ 기준)")
    p.add_argument("--out", help="목록 파일 (ml/ 기준). 비우면 데이터 파일 옆 <이름>.rule-passed.txt")
    return p


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(sys.argv[1:] if argv is None else argv)
    data_path = ML_ROOT / args.data
    rows = load_pairs(data_path)
    list_path, summary_path = default_outputs(data_path)
    if args.out:
        list_path = ML_ROOT / args.out
        summary_path = list_path.with_suffix(".json")
    results = check_rows(rows)
    ids = passed_ids(results)
    list_path.parent.mkdir(parents=True, exist_ok=True)
    list_path.write_text("".join(f"{pair_id}\n" for pair_id in ids), encoding="utf-8", newline="\n")
    summary = {
        "data": {"file": args.data, "sha256": file_sha256(data_path)},
        "validator_version": validator_version(),
        "persona": None,
        **summarize(rows, results),
        "updated_iso": utc_now(),
    }
    write_json_atomic(summary_path, summary)
    print(json.dumps(summary, ensure_ascii=False, indent=1), flush=True)
    print(f"\n규칙 통과 {len(ids)}/{len(rows)}쌍 → {list_path}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
