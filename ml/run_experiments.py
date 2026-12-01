"""비교 실험을 차례로 돌린다: 실험마다 학습 → 평가 → (있으면) 실제 출력 채점. 모델 API 호출 없음.

실험 목록은 `configs/experiments-*.json`. 기준 설정(`base_config`)에 실험마다 `overrides`만 얹는다 —
한 번에 한 가지만 바꿔야 무엇 때문에 달라졌는지 말할 수 있다. 실험의 `kind`:

    train      (기본) 얹은 설정으로 train.py → evaluate.py
    existing   이미 학습한 run. 다시 학습하지 않고 평가만 새로 한다(곡선이 없는 예전 eval.json)
    rule       기준선 1: 서비스의 검증 규칙 (학습 없음)
    embedding  기준선 2: 임베딩 + 선형 분류기
    soup       `from` run의 시드별 모델 가중치를 평균해 모델 하나로 (soup.py)

이미 끝난 실험은 건너뛴다(설정이 같고 결과가 다 있으면). 하나가 실패해도 기록하고 다음으로 간다.
kind rule은 서비스 코드(backend/)를 읽으므로 컨테이너(ml/만 보인다)에서는 실패한다 — 호스트에서 따로:
    ../.venv/Scripts/python.exe run_experiments.py --grid configs/experiments-v1.json --only rule-v3

    docker compose -f ml/docker-compose.yml run --rm train python run_experiments.py \
        --grid configs/experiments-v1.json [--only exp-lora-r8 exp-focal] [--dry-run] [--force]

남기는 것: `artifacts/experiments/<목록 이름>/` 아래 실험별 설정(`<실험>.json`)과 `progress.json`.
표와 그림은 `collect_results.py`, `plot_results.py`.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from common import ARTIFACTS_DIR, ML_ROOT

KINDS = ("train", "existing", "rule", "embedding", "soup")


def load_grid(path: Path) -> dict[str, Any]:
    grid = json.loads(path.read_text(encoding="utf-8"))
    names = [e["name"] for e in grid["experiments"]]
    if len(set(names)) != len(names):
        raise SystemExit("실험 이름이 겹칩니다")
    for exp in grid["experiments"]:
        kind = exp.get("kind", "train")
        if kind not in KINDS:
            raise SystemExit(f"{exp['name']}: 모르는 kind {kind!r}")
        if kind == "soup" and not exp.get("from"):
            raise SystemExit(f"{exp['name']}: kind soup에는 from(재료가 되는 run)이 있어야 합니다")
        if kind in ("rule", "embedding") and not exp.get("data"):
            raise SystemExit(f"{exp['name']}: kind {kind}에는 data가 있어야 합니다")
        if kind != "train" and exp.get("overrides"):
            raise SystemExit(f"{exp['name']}: overrides는 kind train에서만 씁니다")
        if not exp.get("axes"):
            raise SystemExit(f"{exp['name']}: axes가 비었습니다")
    if grid["reference"] not in names:
        raise SystemExit(f"reference {grid['reference']!r}가 실험 목록에 없습니다")
    return grid


def experiment_config(base: dict[str, Any], exp: dict[str, Any]) -> dict[str, Any]:
    """기준 설정에 이 실험의 overrides를 얹은 학습 설정."""
    cfg = {k: v for k, v in base.items() if not k.startswith("_")}
    cfg.update(exp.get("overrides", {}))
    cfg["run_name"] = exp["name"]
    return cfg


def digest_of(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]


def rule_passed_for(data: str) -> str | None:
    """데이터 파일 옆의 규칙 통과 목록(`rule_passed.py`가 만든다). 없으면 None."""
    path = data.removesuffix(".jsonl") + ".rule-passed.txt"
    return path if (ML_ROOT / path).is_file() else None


def data_of(run_dir: Path) -> str | None:
    """이미 학습한 run이 쓴 데이터 파일."""
    for path in sorted(run_dir.glob("seed*/result.json")):
        result = json.loads(path.read_text(encoding="utf-8"))
        if result.get("status") == "done":
            return result["data"]["file"]
    return None


def is_done(run_dir: Path, digest: str, real_csv: str | None, kind: str) -> bool:
    """설정이 같고 평가(곡선 포함)와 실제 출력 채점까지 있으면 끝난 것."""
    marker, eval_path = run_dir / "experiment.json", run_dir / "eval.json"
    if not marker.is_file() or not eval_path.is_file():
        return False
    if json.loads(marker.read_text(encoding="utf-8")).get("digest") != digest:
        return False
    report = json.loads(eval_path.read_text(encoding="utf-8"))
    if any("test_curve" not in seed for seed in report["seeds"].values()):
        return False
    if real_csv and kind != "rule":
        scored = run_dir / f"scored-{Path(real_csv).stem}.json"
        if not scored.is_file() or "against_labels" not in json.loads(scored.read_text(encoding="utf-8")):
            return False
    return True


def steps_for(grid: dict[str, Any], exp: dict[str, Any], config_path: Path, run_dir: Path) -> list[list[str]]:
    """이 실험이 돌릴 명령들."""
    kind, name = exp.get("kind", "train"), exp["name"]
    py = [sys.executable]
    steps: list[list[str]] = []
    if kind == "train":
        steps.append([*py, "train.py", "--config", config_path.as_posix(), "--overwrite"])
        data = json.loads(config_path.read_text(encoding="utf-8"))["data"]
    elif kind == "embedding":
        data = exp["data"]
        steps.append([*py, "train_embedding.py", "--data", data, "--run-name", name, "--overwrite"])
    elif kind == "soup":
        source = ARTIFACTS_DIR / "runs" / exp["from"]
        data = data_of(source)
        if data is None:
            raise FileNotFoundError(f"{source}에 끝난 학습이 없습니다")
        steps.append([*py, "soup.py", "--run", exp["from"], "--out-run", name, "--overwrite"])
    elif kind == "rule":
        data = exp["data"]
    else:
        data = data_of(run_dir)
        if data is None:
            raise FileNotFoundError(f"{run_dir}에 끝난 학습이 없습니다")
    evaluate = [*py, "evaluate.py", "--run", name]
    if kind == "rule":
        evaluate += ["--judge", "rule", "--data", data]
    passed = rule_passed_for(data)
    if passed:
        evaluate += ["--rule-passed", passed]
    steps.append(evaluate)
    real = grid.get("real")
    if real and kind != "rule":  # 규칙 판정기는 저장된 모델이 아니라 score_pairs가 읽지 못한다
        steps.append([*py, "score_pairs.py", "--run", name, "--csv", real["csv"], "--labels", real["labels"]])
    return steps


def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="비교 실험을 차례로 돌린다")
    p.add_argument("--grid", required=True, help="실험 목록 JSON (ml/ 기준)")
    p.add_argument("--only", nargs="+", help="이 이름의 실험만")
    p.add_argument("--force", action="store_true", help="끝난 실험도 다시")
    p.add_argument("--dry-run", action="store_true", help="돌릴 명령만 찍는다")
    args = p.parse_args(sys.argv[1:] if argv is None else argv)

    grid = load_grid(ML_ROOT / args.grid)
    base = json.loads((ML_ROOT / grid["base_config"]).read_text(encoding="utf-8"))
    out_dir = ARTIFACTS_DIR / "experiments" / grid["name"]
    out_dir.mkdir(parents=True, exist_ok=True)
    progress_path = out_dir / "progress.json"
    real_csv = (grid.get("real") or {}).get("csv")
    chosen = [e for e in grid["experiments"] if not args.only or e["name"] in args.only]
    progress: dict[str, Any] = {"grid": grid["name"], "total": len(chosen), "experiments": {}}

    def save() -> None:
        progress["updated"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        progress_path.write_text(json.dumps(progress, ensure_ascii=False, indent=1), encoding="utf-8")

    failed = 0
    for index, exp in enumerate(chosen, start=1):
        name, kind = exp["name"], exp.get("kind", "train")
        run_dir = ARTIFACTS_DIR / "runs" / name
        if kind == "train":
            config = experiment_config(base, exp)
        else:  # 앞서 끝낸 실험의 표식과 같은 값이 나오게, 없는 항목은 넣지 않는다
            config = {"kind": kind, "data": exp.get("data")}
            if exp.get("from"):
                config["from"] = exp["from"]
        digest = digest_of(config)
        config_path = out_dir / f"{name}.json"
        if kind == "train":
            config_path.write_text(json.dumps(config, ensure_ascii=False, indent=1), encoding="utf-8")
        if not args.force and is_done(run_dir, digest, real_csv, kind):
            print(f"[{index}/{len(chosen)}] {name}: 이미 끝남 — 건너뜀", flush=True)
            progress["experiments"][name] = {"status": "skipped"}
            save()
            continue
        try:
            steps = steps_for(grid, exp, config_path.relative_to(ML_ROOT), run_dir)
        except FileNotFoundError as exc:
            print(f"[{index}/{len(chosen)}] {name}: {exc}", flush=True)
            progress["experiments"][name] = {"status": "failed", "error": type(exc).__name__}
            failed += 1
            save()
            continue
        print(f"[{index}/{len(chosen)}] {name} ({kind})", flush=True)
        if args.dry_run:
            for step in steps:
                print("   ", " ".join(step[1:]))
            continue
        started = time.time()
        progress["experiments"][name] = {"status": "running", "started": time.strftime("%H:%M:%S")}
        save()
        code = 0
        for step in steps:
            code = subprocess.run(step, cwd=ML_ROOT, stdout=subprocess.DEVNULL, check=False).returncode
            if code != 0:
                print(f"    실패({code}): {' '.join(step[1:])}", flush=True)
                break
        minutes = round((time.time() - started) / 60, 2)
        if code == 0:
            (run_dir / "experiment.json").write_text(
                json.dumps({"grid": grid["name"], "digest": digest, "kind": kind}, indent=1), encoding="utf-8"
            )
        else:
            failed += 1
        progress["experiments"][name] = {"status": "done" if code == 0 else "failed", "minutes": minutes}
        print(f"    {'끝' if code == 0 else '실패'} · {minutes}분", flush=True)
        save()
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
