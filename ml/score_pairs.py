"""저장된 판정 모델로 임의의 (원문, 고친 문장) 쌍에 점수를 매긴다. 정답이 없는 실제 첨삭 출력용.

`evaluate.py`는 정답이 있는 판정 데이터를 잰다. 이쪽은 정답이 없는 쌍(예: 0단계 시트
`step0/sheets/step0_sheet_main.csv` — 규칙을 통과한 실제 Claude 출력)을 시드마다 채점해, 평가에서 정한
문턱(`runs/<run>/eval.json`)을 넘는 쌍을 적는다. 넘은 쌍이 진짜 위반인지는 사람이 읽어야 안다.

    docker compose -f ml/docker-compose.yml run --rm train python score_pairs.py \
        --run judge-v2 --csv step0/sheets/step0_sheet_main.csv

사람이 시트를 채운 뒤에는(`python ml/step0/tally.py`) `--labels artifacts/data/step0_observed_test_b.jsonl`을
붙이면 사람의 판정과 견준 재현율·오탐률이 `against_labels`에 함께 적힌다.

입력 CSV에는 `original`·`rewritten` 열과 `--id-column`(기본 item_id) 열이 있어야 한다. 입력은 고치지 않는다.
입력이 `.jsonl`이면 판정 데이터(생성기 결과)로 읽는다 — id는 `pair_id`이고, 같은 파일을 `--labels`로 주면
생성 계획이 정한 정답과 견준다(다른 회사 모델이 만든 시험 쌍: docs/guides/external-datagen-guide.md).
결과는 `artifacts/runs/<run>/scored-<csv 이름>.json`. 모델 호출 없음(로컬 추론).
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from common import ARTIFACTS_DIR, ML_ROOT
from judges import LABELS, load_judge
from train_intermediate import utc_now, write_json_atomic


def read_pairs(path: Path, id_column: str) -> list[dict[str, str]]:
    if path.suffix == ".jsonl":
        with path.open(encoding="utf-8") as f:
            rows = [json.loads(line) for line in f if line.strip()]
        missing = [c for c in ("pair_id", "original", "rewritten") if rows and c not in rows[0]]
        if missing:
            raise SystemExit(f"{path.name}에 칸이 없습니다: {missing}")
        return [{"id": r["pair_id"], "original": r["original"], "rewritten": r["rewritten"]} for r in rows]
    with path.open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    missing = [c for c in (id_column, "original", "rewritten") if rows and c not in rows[0]]
    if missing:
        raise SystemExit(f"{path.name}에 열이 없습니다: {missing}")
    return [{"id": r[id_column], "original": r["original"], "rewritten": r["rewritten"]} for r in rows]


def summarize(pairs: Sequence[dict[str, str]], by_seed: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """쌍마다 몇 개 시드가 문턱을 넘겼는지, 시드마다 넘긴 비율."""
    votes: dict[str, int] = {p["id"]: 0 for p in pairs}
    top: dict[str, dict[str, float]] = {p["id"]: dict.fromkeys(LABELS, 0.0) for p in pairs}
    skipped: set[str] = set()
    per_seed: dict[str, Any] = {}
    for seed, entry in by_seed.items():
        flagged = 0
        for pair, scores in zip(pairs, entry["scores"], strict=True):
            if scores is None:
                skipped.add(pair["id"])
                continue
            for name in LABELS:
                top[pair["id"]][name] = max(top[pair["id"]][name], scores[name])
            if max(scores[name] for name in LABELS) > entry["threshold"]:
                votes[pair["id"]] += 1
                flagged += 1
        judged = sum(1 for s in entry["scores"] if s is not None)
        per_seed[seed] = {
            "threshold": entry["threshold"],
            "judged": judged,
            "flagged": flagged,
            "flagged_rate": round(flagged / judged, 4) if judged else None,
        }
    seeds = len(by_seed)
    flagged_pairs = [
        {
            "id": p["id"],
            "seeds_flagged": votes[p["id"]],
            "max_scores": {k: round(v, 4) for k, v in top[p["id"]].items()},
            "original": p["original"],
            "rewritten": p["rewritten"],
        }
        for p in pairs
        if votes[p["id"]]
    ]
    flagged_pairs.sort(key=lambda item: (-item["seeds_flagged"], item["id"]))
    return {
        "pairs": len(pairs),
        "skipped_too_long": sorted(skipped),
        "per_seed": per_seed,
        "flagged_by_any_seed": len(flagged_pairs),
        "flagged_by_majority": sum(1 for item in flagged_pairs if item["seeds_flagged"] * 2 > seeds),
        "flagged_by_all_seeds": sum(1 for item in flagged_pairs if item["seeds_flagged"] == seeds),
        "flagged_pairs": flagged_pairs,
    }


def load_labels(path: Path) -> dict[str, bool]:
    """사람이 채점한 JSONL(`step0/tally.py`가 쓴 것)에서 pair_id → 위반인가(네 라벨 중 하나라도 예)."""
    out: dict[str, bool] = {}
    with path.open(encoding="utf-8") as f:
        for line in f:
            if line.strip():
                row = json.loads(line)
                out[row["pair_id"]] = any(row["labels"].values())
    return out


def against_labels(
    pairs: Sequence[dict[str, str]], by_seed: dict[str, dict[str, Any]], labels: dict[str, bool]
) -> dict[str, Any]:
    """사람의 판정이 있는 쌍만으로 시드마다 재현율과 오탐률. 판정이 없는 쌍(안 읽음·보류)은 뺀다."""
    per_seed: dict[str, Any] = {}
    for seed, entry in by_seed.items():
        hit = miss = false_alarm = quiet = 0
        for pair, scores in zip(pairs, entry["scores"], strict=True):
            if scores is None or pair["id"] not in labels:
                continue
            flagged = max(scores[name] for name in LABELS) > entry["threshold"]
            if labels[pair["id"]]:
                hit, miss = hit + flagged, miss + (not flagged)
            else:
                false_alarm, quiet = false_alarm + flagged, quiet + (not flagged)
        per_seed[seed] = {
            "violations": hit + miss,
            "violation_recall": round(hit / (hit + miss), 4) if hit + miss else None,
            "normals": false_alarm + quiet,
            "false_positive_rate": round(false_alarm / (false_alarm + quiet), 4)
            if false_alarm + quiet
            else None,
        }
    labelled = sum(1 for p in pairs if p["id"] in labels)
    return {"labelled": labelled, "unlabelled": len(pairs) - labelled, "per_seed": per_seed}


def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="저장된 판정 모델로 정답 없는 쌍을 채점한다")
    p.add_argument(
        "--labels",
        help="사람이 채점한 JSONL (ml/ 기준, step0/tally.py가 쓴 step0_observed_test_b.jsonl). "
        "주면 사람의 판정과 견준 재현율·오탐률을 함께 적는다",
    )
    p.add_argument("--run", required=True, help="train.py의 run-name. evaluate.py를 먼저 돌려 둔다")
    p.add_argument("--csv", required=True, help="쌍이 든 CSV 또는 판정 데이터 JSONL (ml/ 기준)")
    p.add_argument("--id-column", default="item_id")
    p.add_argument("--batch", type=int, default=64)
    args = p.parse_args(sys.argv[1:] if argv is None else argv)

    run_dir = ARTIFACTS_DIR / "runs" / args.run
    eval_path = run_dir / "eval.json"
    if not eval_path.is_file():
        raise SystemExit(f"{eval_path}가 없습니다. evaluate.py --run {args.run}을 먼저 돌립니다")
    thresholds = {
        k: v["threshold"] for k, v in json.loads(eval_path.read_text(encoding="utf-8"))["seeds"].items()
    }
    csv_path = ML_ROOT / args.csv
    pairs = read_pairs(csv_path, args.id_column)

    by_seed: dict[str, dict[str, Any]] = {}
    for result_path in sorted(run_dir.glob("seed*/result.json")):
        result = json.loads(result_path.read_text(encoding="utf-8"))
        seed = str(result["seed"])
        if result.get("status") != "done" or seed not in thresholds:
            continue
        judge = load_judge(ML_ROOT / result["model_dir"], batch=args.batch)
        scores = judge.score_pairs([(pair["original"], pair["rewritten"]) for pair in pairs])
        by_seed[seed] = {"threshold": thresholds[seed], "scores": scores}
        print(f"[{seed}] 채점 {len(scores)}쌍", flush=True)
    if not by_seed:
        raise SystemExit(f"{run_dir}에 평가까지 끝난 시드가 없습니다")

    out = {"run_name": args.run, "csv": args.csv, **summarize(pairs, by_seed), "updated_iso": utc_now()}
    keys = ["pairs", "per_seed", "flagged_by_any_seed", "flagged_by_majority", "flagged_by_all_seeds"]
    if args.labels:
        out["against_labels"] = {
            "file": args.labels,
            **against_labels(pairs, by_seed, load_labels(ML_ROOT / args.labels)),
        }
        keys.append("against_labels")
    out_path = run_dir / f"scored-{csv_path.stem}.json"
    write_json_atomic(out_path, out)
    brief = {k: out[k] for k in keys}
    print(json.dumps(brief, ensure_ascii=False, indent=1))
    print(f"→ {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
