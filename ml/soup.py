"""시드마다 학습한 모델들의 가중치를 평균해 모델 하나로 만든다 ("모델 수프"). 학습 컨테이너에서 돈다.

왜: 판정 모델은 시드에 따라 실제 출력 성능이 크게 다르다(judge-v5: 재현율 76~95%). 다섯을 함께 쓰면
안정되지만 서비스에 싣기에는 2.9GB다. 같은 시작점에서 미세조정한 모델들은 가중치를 평균해도 한 모델처럼
동작하는 경우가 많다 — 크기는 모델 하나 그대로다. 되는지는 재 봐야 안다(머리는 시드마다 다르게 시작한다).

    docker compose -f ml/docker-compose.yml run --rm train \
        python soup.py --run judge-v5 --out-run judge-v5-soup

결과는 `artifacts/runs/<out-run>/seed0/` — `evaluate.py`·`score_pairs.py`·`export_judge.py`가
보통의 run처럼 읽는다. 정수 버퍼(위치 번호 등)는 평균하지 않고 첫 모델의 것을 쓴다.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from common import ARTIFACTS_DIR, ML_ROOT
from train_intermediate import utc_now, write_json_atomic


def done_results(run_dir: Path) -> list[dict[str, Any]]:
    """끝난 시드의 result.json들 (시드 순)."""
    results = []
    for path in sorted(run_dir.glob("seed*/result.json")):
        result = json.loads(path.read_text(encoding="utf-8"))
        if result.get("status") == "done":
            results.append(result)
    return sorted(results, key=lambda r: r["seed"])


def soup_result(results: Sequence[dict[str, Any]], run: str, out_run: str) -> dict[str, Any]:
    """평균한 모델의 result.json. 평가가 읽는 칸(상태·시드·데이터·모델 위치)과 출처를 적는다."""
    first = results[0]
    if len({r["data"]["sha256"] for r in results}) != 1:
        raise ValueError("시드마다 학습 데이터가 다릅니다. 같은 데이터로 학습한 모델만 평균합니다")
    return {
        "status": "done",
        "seed": 0,
        "version": f"{first['version'].rsplit(':', 1)[0]}:soup{len(results)}",
        "soup": {"from_run": run, "seeds": [r["seed"] for r in results]},
        "hyperparameters": first["hyperparameters"],
        "data": first["data"],
        "rows": first["rows"],
        "params": first.get("params"),
        "minutes": round(sum(r["minutes"] for r in results), 2),  # 재료를 만드는 데 든 시간
        "model_dir": f"artifacts/runs/{out_run}/seed0/model",
        "finished": utc_now(),
    }


def average_state(states: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """같은 모양의 가중치들을 평균한다. 실수 텐서만 평균하고 나머지는 첫 것을 쓴다."""
    out = {}
    for key, value in states[0].items():
        if value.is_floating_point():
            out[key] = sum(state[key].float() for state in states) / len(states)
        else:
            out[key] = value
    return out


def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="시드별 모델의 가중치를 평균한다")
    p.add_argument("--run", required=True, help="재료가 되는 run (시드가 둘 이상 끝나 있어야 한다)")
    p.add_argument("--out-run", required=True, help="평균한 모델을 둘 run 이름")
    p.add_argument("--overwrite", action="store_true")
    args = p.parse_args(sys.argv[1:] if argv is None else argv)

    results = done_results(ARTIFACTS_DIR / "runs" / args.run)
    if len(results) < 2:
        print(f"{args.run}에 끝난 시드가 둘 이상 있어야 합니다", file=sys.stderr)
        return 2
    out_dir = ARTIFACTS_DIR / "runs" / args.out_run
    if out_dir.exists():
        if not args.overwrite:
            print(f"이미 있습니다: {out_dir} (덮어쓰려면 --overwrite)", file=sys.stderr)
            return 2
        shutil.rmtree(out_dir)
    result = soup_result(results, args.run, args.out_run)

    from safetensors.torch import load_file, save_file

    sources = [ML_ROOT / r["model_dir"] for r in results]
    averaged = average_state([load_file(src / "model.safetensors") for src in sources])
    model_dir = out_dir / "seed0" / "model"
    shutil.copytree(sources[0], model_dir, copy_function=shutil.copyfile)
    save_file(averaged, model_dir / "model.safetensors", metadata={"format": "pt"})
    info = json.loads((sources[0] / "judge.json").read_text(encoding="utf-8"))
    write_json_atomic(model_dir / "judge.json", {**info, "version": result["version"]})
    write_json_atomic(out_dir / "seed0" / "result.json", result)
    print(f"{len(results)}개 시드 평균 → {model_dir} ({result['version']})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
