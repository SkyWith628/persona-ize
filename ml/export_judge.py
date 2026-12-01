"""학습한 판정 모델 하나를 서비스가 읽는 폴더로 내보낸다. 호스트에서 돈다(모델 호출 없음).

서비스(`backend/app/ai/judge.py`)는 모델 폴더의 `judge.json`에서 문턱을 읽는다. 학습이 남긴 `judge.json`에는
문턱이 없다 — 문턱은 평가(`evaluate.py`)가 검증 묶음의 정상 쌍으로 오탐률에 맞춰 정하기 때문이다.
이 스크립트가 그 값을 옮겨 적고, 어느 실험·시드·데이터에서 나왔는지와 그 시드의 시험 점수를 함께 남긴다.

    ../.venv/Scripts/python.exe export_judge.py --run exp-v4-focal --out ../models/judge
    ../.venv/Scripts/python.exe export_judge.py --run exp-v4-focal --seed 44 --out ../models/judge --overwrite

시드를 주지 않으면 검증 손실이 가장 낮은 시드를 고른다(시험 묶음 점수로 고르지 않는다 — 그러면 시험 점수가
부풀려진다). 내보낸 폴더는 저장소에 넣지 않는다(가중치 570MB).
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from common import ARTIFACTS_DIR


def pick_seed(results: dict[str, dict[str, Any]]) -> str:
    """검증 손실이 가장 낮은 시드. 같으면 번호가 작은 쪽."""
    return min(results, key=lambda seed: (results[seed]["best"]["val_loss"], int(seed)))


def judge_info(
    base: dict[str, Any], report: dict[str, Any], run: str, seed: str, fpr: float
) -> dict[str, Any]:
    """서비스가 읽는 `judge.json`. 학습이 쓴 것(판·max_len·라벨·데이터 해시)에 문턱과 출처를 더한다."""
    test = report["test"]
    return {
        **base,
        "threshold": report["threshold"],
        "threshold_target_fpr": fpr,
        "source": {"run": run, "seed": int(seed)},
        "test": {
            "violation_recall": test["violation_recall"],
            "false_positive_rate": test["false_positive_rate"],
            "violations": test["violations"],
            "normals": test["normals"],
        },
    }


def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="판정 모델 하나를 서비스용 폴더로 내보낸다")
    p.add_argument("--run", required=True, help="train.py의 run-name. evaluate.py까지 끝나 있어야 한다")
    p.add_argument("--seed", help="내보낼 시드. 비우면 검증 손실이 가장 낮은 시드")
    p.add_argument("--out", type=Path, required=True, help="내보낼 폴더")
    p.add_argument("--overwrite", action="store_true")
    args = p.parse_args(sys.argv[1:] if argv is None else argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    run_dir = ARTIFACTS_DIR / "runs" / args.run
    eval_path = run_dir / "eval.json"
    if not eval_path.is_file():
        print(f"{eval_path}가 없습니다. evaluate.py --run {args.run}을 먼저 돌립니다", file=sys.stderr)
        return 2
    report = json.loads(eval_path.read_text(encoding="utf-8"))
    results = {}
    for path in sorted(run_dir.glob("seed*/result.json")):
        result = json.loads(path.read_text(encoding="utf-8"))
        if result.get("status") == "done" and str(result["seed"]) in report["seeds"]:
            results[str(result["seed"])] = result
    if not results:
        print(f"{run_dir}에 평가까지 끝난 시드가 없습니다", file=sys.stderr)
        return 2
    seed = args.seed or pick_seed(results)
    if seed not in results:
        print(f"시드 {seed}의 결과가 없습니다 (있는 시드: {sorted(results)})", file=sys.stderr)
        return 2
    if args.out.exists():
        if not args.overwrite:
            print(f"이미 있습니다: {args.out} (덮어쓰려면 --overwrite)", file=sys.stderr)
            return 2
        shutil.rmtree(args.out)

    model_dir = run_dir / f"seed{seed}" / "model"
    # 내용만 복사한다. 학습 컨테이너(root)가 만든 파일의 권한까지 옮기면 서비스 컨테이너(비루트)가 못 읽는다
    shutil.copytree(model_dir, args.out, copy_function=shutil.copyfile)
    base = json.loads((model_dir / "judge.json").read_text(encoding="utf-8"))
    info = judge_info(base, report["seeds"][seed], args.run, seed, report["target_fpr"])
    (args.out / "judge.json").write_text(
        json.dumps(info, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
    )
    size_mb = sum(f.stat().st_size for f in args.out.rglob("*") if f.is_file()) / 2**20
    print(json.dumps(info, ensure_ascii=False, indent=1))
    print(f"→ {args.out} ({size_mb:.0f}MB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
