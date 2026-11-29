"""임베딩 판정기 학습(방법 2): e5-small 임베딩 위에 선형 분류기 한 층. 몇 초면 끝난다.

미세조정 모델(`train.py`)과 견줄 "가장 싸게 얻는 수준"이다. 임베딩 모델은 학습하지 않는다.

    특징     [u, v, |u − v|, u × v], 학습 묶음의 평균·표준편차로 맞춘다 (judges/embedding.py)
    손실     라벨별 이진 교차 엔트로피 + 라벨별 pos_weight (train.py와 같은 가중치)
    고르는 것 가중치 감쇠 하나. 후보마다 끝까지 맞춘 뒤 검증 묶음 손실이 가장 낮은 값을 쓴다
    시드     없다. 0에서 시작해 끝까지 맞추므로 돌릴 때마다 같다. 결과 폴더 이름만 `seed0`이다
             (evaluate.py가 `seed*/result.json`을 읽는다)

실행 (저장소 맨 위에서):
    docker compose -f ml/docker-compose.yml run --rm train python train_embedding.py \
      --data artifacts/data/datagen-v1/synthetic-v1-seed42.jsonl --run-name embedding-v1
    docker compose -f ml/docker-compose.yml run --rm train python evaluate.py --run embedding-v1

결과는 `ml/artifacts/runs/<run-name>/seed0/` (model/judge.json, model/classifier.pt, result.json).
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from collections.abc import Sequence
from typing import Any

from common import ML_ROOT, artifact_dir
from judges import LABELS
from judges.data import file_sha256, label_vector, leaked_groups, load_pairs, pos_weights, split_rows
from judges.embedding import CLASSIFIER_FILE, ENCODER, choose_l2, embed, load_encoder, pair_features
from train import f1_at_half
from train_intermediate import write_json_atomic

L2_GRID = (1e-3, 1e-2, 1e-1, 1.0, 10.0)  # 손실에 가중치 제곱의 합으로 더한다
SEED_DIR = "seed0"


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="임베딩 판정기 학습 (e5-small + 선형 분류기)")
    p.add_argument("--data", required=True, help="판정 데이터 JSONL (ml/ 기준)")
    p.add_argument("--run-name", required=True, help="결과 폴더 이름 (artifacts/runs/<run-name>)")
    p.add_argument("--encoder", default=ENCODER)
    p.add_argument("--pos-weight-cap", type=float, default=10.0)
    p.add_argument("--batch", type=int, default=64)
    p.add_argument("--overwrite", action="store_true")
    return p


def features(encoder: Any, rows: Sequence[dict[str, Any]], batch: int) -> tuple[Any, Any]:
    import torch

    u = embed(encoder, [r["original"] for r in rows], batch)
    v = embed(encoder, [r["rewritten"] for r in rows], batch)
    return pair_features(u, v), torch.tensor([label_vector(r) for r in rows])


def fit(x: Any, y: Any, pos_weight: Sequence[float], l2: float) -> tuple[Any, Any]:
    """선형 분류기를 끝까지 맞춘다 (L-BFGS, 0에서 시작)."""
    import torch

    weight = torch.zeros(len(LABELS), x.shape[1], requires_grad=True)
    bias = torch.zeros(len(LABELS), requires_grad=True)
    loss_fn = torch.nn.BCEWithLogitsLoss(pos_weight=torch.tensor(pos_weight))
    opt = torch.optim.LBFGS([weight, bias], max_iter=500, line_search_fn="strong_wolfe")

    def closure() -> Any:
        opt.zero_grad()
        loss = loss_fn(x @ weight.T + bias, y) + l2 * (weight**2).sum()
        loss.backward()
        return loss

    opt.step(closure)
    return weight.detach(), bias.detach()


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(sys.argv[1:] if argv is None else argv)
    import torch

    data_path = ML_ROOT / args.data
    by_split = split_rows(load_pairs(data_path))
    leaked = leaked_groups(by_split)
    if leaked:
        raise SystemExit(f"같은 초안이 두 묶음에 걸쳐 있습니다: {leaked[:5]} (모두 {len(leaked)}개)")
    if not by_split["train"] or not by_split["validation"]:
        raise SystemExit("학습 묶음이나 검증 묶음이 비었습니다")
    run_dir = artifact_dir("runs", args.run_name)
    if any(run_dir.iterdir()):
        if not args.overwrite:
            raise SystemExit(f"{run_dir}에 예전 결과가 있습니다. --overwrite를 붙이거나 run-name을 바꿉니다")
        shutil.rmtree(run_dir)
        run_dir.mkdir(parents=True)

    started = time.time()
    encoder = load_encoder(args.encoder)
    train_x, train_y = features(encoder, by_split["train"], args.batch)
    val_x, val_y = features(encoder, by_split["validation"], args.batch)
    mean, std = train_x.mean(dim=0), train_x.std(dim=0).clamp_min(1e-6)
    train_x, val_x = (train_x - mean) / std, (val_x - mean) / std
    weights = pos_weights(by_split["train"], args.pos_weight_cap)
    val_loss_fn = torch.nn.BCEWithLogitsLoss(pos_weight=torch.tensor(weights))

    fitted: dict[float, tuple[Any, Any]] = {}
    val_losses: dict[float, float] = {}
    for l2 in L2_GRID:
        fitted[l2] = fit(train_x, train_y, weights, l2)
        weight, bias = fitted[l2]
        val_losses[l2] = round(float(val_loss_fn(val_x @ weight.T + bias, val_y)), 5)
        print(f"가중치 감쇠 {l2:g} · 검증 손실 {val_losses[l2]}", flush=True)
    l2 = choose_l2(val_losses)
    weight, bias = fitted[l2]
    val_scores = torch.sigmoid(val_x @ weight.T + bias).tolist()

    data_version = data_path.parent.name
    version = f"judge:embedding:{args.encoder.rsplit('/', 1)[-1]}:{data_version}"
    seed_dir = run_dir / SEED_DIR
    model_dir = seed_dir / "model"
    model_dir.mkdir(parents=True)
    torch.save({"weight": weight, "bias": bias, "mean": mean, "std": std}, model_dir / CLASSIFIER_FILE)
    sha = file_sha256(data_path)
    write_json_atomic(
        model_dir / "judge.json",
        {
            "kind": "embedding",
            "version": version,
            "encoder": args.encoder,
            "labels": list(LABELS),
            "data_sha256": sha,
        },
    )
    result = {
        "status": "done",
        "seed": 0,
        "version": version,
        "best": {
            "l2": l2,
            "val_loss": val_losses[l2],
            "val_f1_at_0.5": f1_at_half(val_scores, val_y.tolist()),
        },
        "val_loss_by_l2": {f"{k:g}": v for k, v in val_losses.items()},
        "pos_weight": weights,
        "minutes": round((time.time() - started) / 60, 2),
        "model_dir": model_dir.relative_to(ML_ROOT).as_posix(),
        "data": {"file": args.data, "sha256": sha, "rows": {k: len(v) for k, v in by_split.items()}},
    }
    write_json_atomic(seed_dir / "result.json", result)
    print(json.dumps({k: result[k] for k in ("version", "best", "minutes")}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
