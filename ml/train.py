"""판정 모델 학습: 원문과 고친 문장을 넣으면 네 라벨의 점수를 내는 모델을 미세조정한다.

중간 과제 학습(`train_intermediate.py`)이 저장한 모델을 라벨 4개짜리 새 머리로 읽어, 합성 쌍
(`python -m data.generate`의 결과)으로 학습한다. 설계는 docs/design/ml-judge-design-2026-11-25.md.

    손실      라벨마다 이진 교차 엔트로피, 드문 라벨에 가중치(pos_weight). `loss: focal`이면 focal.
              label_smoothing > 0이면 학습 때 정답을 누그러뜨린다(점수가 0과 1에 몰리는 것을 줄인다)
    방법      method: full(전체 미세조정, 기본) · head(본체를 얼리고 머리만) · lora(어댑터만, 저장 때 합침)
              layer_decay < 1이면 아래 층일수록 학습률을 줄인다(전체 미세조정에서만)
    데이터 양  train_fraction < 1이면 학습 묶음의 초안을 그 비율만 쓴다(비율이 커지면 앞의 것을 품는다)
    멈춤      에폭마다 검증 묶음의 손실을 재고, patience번 잇달아 안 나아지면 멈춘다
    남기는 것  검증 손실이 가장 낮았던 에폭의 모델
    긴 입력    토큰이 max_len을 넘는 쌍은 자르지 않고 뺀다(몇 개인지 기록)

실행 (저장소 맨 위에서):
    docker compose -f ml/docker-compose.yml run --rm train python train.py --config configs/judge-v1.json
    ... --seeds 42 --max-steps 20 --run-name judge-smoke --overwrite     # 도는지만 확인

결과물은 `ml/artifacts/runs/<run-name>/` 아래:
    summary.json          시드별 핵심 값과 평균·표준편차
    seed<N>/result.json   에폭별 기록, 설정, 데이터 해시, 코드 판
    seed<N>/log.jsonl     일어난 일을 한 줄씩
    seed<N>/model/        가장 좋았던 모델과 토크나이저, judge.json(판정기가 읽는 정보)

시험 묶음은 여기서 읽지 않는다. 점수는 `evaluate.py`가 낸다.
torch는 함수 안에서만 불러온다. 순수 로직(tests/test_train.py)은 호스트에서도 돈다.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import shutil
import statistics
import sys
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from common import ML_ROOT, artifact_dir, cap_gpu_memory, set_seed, uses_token_type_ids
from judges import LABELS
from judges.data import file_sha256, label_vector, leaked_groups, load_pairs, pos_weights, split_rows
from judges.finetuned import fit_within
from train_intermediate import (
    RunLog,
    ensure_pair_format,
    epoch_seed,
    make_batches,
    model_slug,
    read_git_commit,
    utc_now,
    write_json_atomic,
)

METHODS = ("full", "head", "lora")
LOSSES = ("bce", "focal")

DEFAULTS: dict[str, Any] = {
    "base": None,  # 중간 과제 학습이 저장한 폴더(ml/ 기준) 또는 허브 모델 이름
    "data": None,  # 판정 데이터 JSONL (ml/ 기준)
    "run_name": None,
    "seeds": [42],
    "epochs": 5,
    "patience": 1,  # 검증 손실이 이만큼 잇달아 안 나아지면 멈춘다
    "batch": 32,
    "eval_batch": 128,
    "max_len": 256,
    "lr": 2e-5,
    "warmup": 0.06,
    "weight_decay": 0.01,
    "clip": 1.0,
    "pos_weight_cap": 10.0,
    "method": "full",  # full | head | lora
    "lora_r": 8,
    "lora_alpha": 16,
    "lora_dropout": 0.1,
    "layer_decay": 1.0,  # 층별 학습률: 한 층 내려갈 때마다 곱하는 값 (1이면 끔)
    "loss": "bce",  # bce | focal
    "focal_gamma": 2.0,
    "label_smoothing": 0.0,  # 정답 0/1을 eps/2, 1-eps/2로 누그러뜨린다 (지나친 확신을 줄인다)
    "train_fraction": 1.0,  # 학습 묶음의 초안 가운데 쓸 비율
    "max_steps": None,  # 스텝 상한 (확인용)
    "amp": True,
    "overwrite": False,
    "git_commit": None,
}


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="의미 보존 판정 모델 학습 (라벨 4개, 다중 라벨)")
    p.add_argument("--config", help="기본값을 담은 JSON (configs/judge-*.json). 명령줄이 이긴다")
    p.add_argument("--base", help="시작 모델: 저장된 폴더(ml/ 기준)나 허브 이름")
    p.add_argument("--data", help="판정 데이터 JSONL (ml/ 기준)")
    p.add_argument("--run-name")
    p.add_argument("--seeds", type=int, nargs="+", help="시드마다 한 번씩 학습한다")
    p.add_argument("--epochs", type=int)
    p.add_argument("--patience", type=int)
    p.add_argument("--batch", type=int)
    p.add_argument("--eval-batch", type=int)
    p.add_argument("--max-len", type=int)
    p.add_argument("--lr", type=float)
    p.add_argument("--warmup", type=float)
    p.add_argument("--weight-decay", type=float)
    p.add_argument("--clip", type=float)
    p.add_argument("--pos-weight-cap", type=float)
    p.add_argument("--method", choices=METHODS, help="full 전체 · head 머리만 · lora 어댑터만")
    p.add_argument("--lora-r", type=int)
    p.add_argument("--lora-alpha", type=float)
    p.add_argument("--lora-dropout", type=float)
    p.add_argument("--layer-decay", type=float, help="층별 학습률 감쇠 (1이면 끔)")
    p.add_argument("--loss", choices=LOSSES)
    p.add_argument("--focal-gamma", type=float)
    p.add_argument("--label-smoothing", type=float, help="라벨 스무딩 (0 이상 0.5 미만, 0이면 끔)")
    p.add_argument("--train-fraction", type=float, help="학습 묶음의 초안 가운데 쓸 비율 (0 초과 1 이하)")
    p.add_argument("--max-steps", type=int)
    p.add_argument("--amp", action=argparse.BooleanOptionalAction)
    p.add_argument("--overwrite", action=argparse.BooleanOptionalAction, help="있던 결과를 지우고 새로")
    p.add_argument("--git-commit")
    return p


def build_config(argv: Sequence[str]) -> dict[str, Any]:
    """기본값 ← 설정 파일 ← 명령줄 순서로 덮어쓴 설정."""
    args = vars(build_parser().parse_args(list(argv)))
    cfg = dict(DEFAULTS)
    config_path = args.pop("config")
    if config_path:
        with open(config_path, encoding="utf-8") as f:
            from_file = json.load(f)
        unknown = sorted(k for k in from_file if k not in DEFAULTS and not k.startswith("_"))
        if unknown:
            raise SystemExit(f"설정 파일에 모르는 항목이 있습니다: {unknown}")
        cfg.update({k: v for k, v in from_file.items() if not k.startswith("_")})
    cfg.update({k: v for k, v in args.items() if v is not None})
    return validate_config(cfg)


def validate_config(cfg: dict[str, Any]) -> dict[str, Any]:
    for key in ("base", "data", "run_name"):
        if not cfg[key]:
            raise SystemExit(f"{key}가 없습니다 (--{key.replace('_', '-')} 또는 설정 파일)")
    if not cfg["seeds"] or len(set(cfg["seeds"])) != len(cfg["seeds"]):
        raise SystemExit("seeds는 서로 다른 값으로 하나 이상 적습니다")
    for key in ("epochs", "batch", "eval_batch", "max_len"):
        if cfg[key] < 1:
            raise SystemExit(f"{key}는 1 이상이어야 합니다")
    if cfg["patience"] < 0:
        raise SystemExit("patience는 0 이상입니다 (0이면 끝까지 돈다)")
    if not 0 <= cfg["warmup"] < 1:
        raise SystemExit("warmup은 0 이상 1 미만입니다")
    if cfg["method"] not in METHODS:
        raise SystemExit(f"method는 {METHODS} 중 하나입니다")
    if cfg["loss"] not in LOSSES:
        raise SystemExit(f"loss는 {LOSSES} 중 하나입니다")
    if not 0 < cfg["train_fraction"] <= 1:
        raise SystemExit("train_fraction은 0 초과 1 이하입니다")
    if not 0 < cfg["layer_decay"] <= 1:
        raise SystemExit("layer_decay는 0 초과 1 이하입니다")
    if cfg["layer_decay"] < 1 and cfg["method"] != "full":
        raise SystemExit("layer_decay는 method가 full일 때만 씁니다")
    if not 0 <= cfg["label_smoothing"] < 0.5:
        raise SystemExit("label_smoothing은 0 이상 0.5 미만입니다")
    if cfg["lora_r"] < 1 or cfg["focal_gamma"] < 0:
        raise SystemExit("lora_r은 1 이상, focal_gamma는 0 이상입니다")
    if any(c in cfg["run_name"] for c in '/\\:*?"<>| '):
        raise SystemExit("run-name에는 폴더 이름에 못 쓰는 글자를 넣을 수 없습니다")
    return cfg


def resolve_base(base: str) -> str:
    """ml/ 아래에 그 폴더가 있으면 그 경로, 없으면 허브 이름으로 본다."""
    local = ML_ROOT / base
    return str(local) if local.is_dir() else base


def base_label(base: str) -> str:
    """시작 모델을 짧은 이름으로. `artifacts/runs/intermediate-v1/skt__A.X-Encoder-base/model` → 폴더 이름."""
    parts = Path(base).parts
    if len(parts) >= 2 and parts[-1] == "model":
        return parts[-2]
    return model_slug(base)


# ---------------------------------------------------------------- 멈춤 판단·점수 (순수 로직)
def should_stop(val_losses: Sequence[float], patience: int) -> bool:
    """가장 좋았던 에폭 뒤로 patience번 잇달아 안 나아졌으면 참. patience가 0이면 멈추지 않는다."""
    if patience <= 0 or not val_losses:
        return False
    best = min(range(len(val_losses)), key=val_losses.__getitem__)
    return len(val_losses) - 1 - best >= patience


def best_epoch(val_losses: Sequence[float]) -> int:
    """검증 손실이 가장 낮은 에폭(1부터). 같으면 앞선 것."""
    return min(range(len(val_losses)), key=val_losses.__getitem__) + 1


def f1_at_half(scores: Sequence[Sequence[float]], targets: Sequence[Sequence[float]]) -> dict[str, float]:
    """문턱 0.5에서 라벨별 F1과 그 평균. 학습 중 흐름을 보는 용도다(문턱을 맞춘 점수는 evaluate.py)."""
    out: dict[str, float] = {}
    for j, name in enumerate(LABELS):
        tp = sum(1 for s, t in zip(scores, targets, strict=True) if s[j] >= 0.5 and t[j] >= 0.5)
        fp = sum(1 for s, t in zip(scores, targets, strict=True) if s[j] >= 0.5 and t[j] < 0.5)
        fn = sum(1 for s, t in zip(scores, targets, strict=True) if s[j] < 0.5 and t[j] >= 0.5)
        out[name] = round(2 * tp / (2 * tp + fp + fn), 4) if tp else 0.0
    out["macro"] = round(sum(out[name] for name in LABELS) / len(LABELS), 4)
    return out


def mean_std(values: Sequence[float]) -> dict[str, float]:
    return {
        "mean": round(statistics.fmean(values), 5),
        "std": round(statistics.stdev(values), 5) if len(values) > 1 else 0.0,
    }


# ---------------------------------------------------------------- 방법·데이터 양 (순수 로직)
def take_fraction(rows: Sequence[dict[str, Any]], fraction: float) -> list[dict[str, Any]]:
    """초안(group) 단위로 `fraction`만 남긴다. 초안 id의 해시 순서로 고르므로 시드와 상관없이 같고,
    비율이 커지면 작은 비율의 초안을 모두 품는다(데이터 양 곡선의 점들이 서로 이어진다)."""
    if fraction >= 1:
        return list(rows)
    groups = sorted({r["group_id"] for r in rows}, key=lambda g: hashlib.sha256(g.encode()).hexdigest())
    keep = set(groups[: max(1, math.ceil(len(groups) * fraction))])
    return [r for r in rows if r["group_id"] in keep]


def smooth_target(value: float, eps: float) -> float:
    """정답 하나를 누그러뜨린 값: 0 → eps/2, 1 → 1 − eps/2. 검증 손실에는 쓰지 않는다(학습 때만)."""
    return value * (1 - eps) + eps / 2


_LAYER = re.compile(r"(?:^|\.)layers?\.(\d+)\.")


def layer_depth(name: str, num_layers: int) -> int:
    """매개변수 이름 → 깊이. 임베딩 0, 층 i는 i+1, 그 밖(머리)은 num_layers+1."""
    found = _LAYER.search(name)
    if found:
        return int(found.group(1)) + 1
    return 0 if "embeddings" in name else num_layers + 1


def layer_lrs(names: Sequence[str], lr: float, decay: float) -> dict[str, float]:
    """층별 학습률. 머리가 `lr`이고 한 층 내려갈 때마다 `decay`를 곱한다."""
    indices = [int(m.group(1)) for m in map(_LAYER.search, names) if m]
    num_layers = max(indices) + 1 if indices else 0
    top = num_layers + 1
    return {name: lr * decay ** (top - layer_depth(name, num_layers)) for name in names}


# ---------------------------------------------------------------- 데이터 → 토큰
def encode_rows(rows: Sequence[dict[str, Any]], tokenizer: Any, max_len: int, use_types: bool) -> dict:
    """쌍을 토큰으로 바꾼다. max_len을 넘는 쌍은 빼고 그 pair_id를 함께 돌려준다."""
    enc = tokenizer(
        [r["original"] for r in rows],
        [r["rewritten"] for r in rows],
        return_token_type_ids=use_types,
        return_attention_mask=False,
    )
    keep = fit_within([len(x) for x in enc["input_ids"]], max_len)
    kept = set(keep)
    return {
        "ids": [enc["input_ids"][i] for i in keep],
        "types": [enc["token_type_ids"][i] for i in keep] if use_types else None,
        "lengths": [len(enc["input_ids"][i]) for i in keep],
        "targets": [label_vector(rows[i]) for i in keep],
        "skipped": [rows[i]["pair_id"] for i in range(len(rows)) if i not in kept],
        "pad_id": tokenizer.pad_token_id,
    }


def collate(enc: dict[str, Any], rows: Sequence[int], device: Any) -> tuple[dict[str, Any], Any]:
    import torch

    width = max(enc["lengths"][i] for i in rows)
    pad = enc["pad_id"]
    batch = {
        "input_ids": torch.tensor([enc["ids"][i] + [pad] * (width - enc["lengths"][i]) for i in rows]),
        "attention_mask": torch.tensor(
            [[1] * enc["lengths"][i] + [0] * (width - enc["lengths"][i]) for i in rows]
        ),
    }
    if enc["types"] is not None:
        batch["token_type_ids"] = torch.tensor(
            [enc["types"][i] + [0] * (width - enc["lengths"][i]) for i in rows]
        )
    targets = torch.tensor([enc["targets"][i] for i in rows], dtype=torch.float32)
    return {k: v.to(device) for k, v in batch.items()}, targets.to(device)


# ---------------------------------------------------------------- 학습 (torch)
def evaluate_split(
    model: Any, enc: dict[str, Any], cfg: dict[str, Any], loss_fn: Any, device: Any, amp: bool
):
    """묶음 하나의 평균 손실과 쌍마다의 점수."""
    import torch

    model.eval()
    order = sorted(range(len(enc["lengths"])), key=lambda i: -enc["lengths"][i])
    scores: list[list[float]] = [[] for _ in order]
    total = 0.0
    with torch.inference_mode(), torch.autocast(device.type, dtype=torch.float16, enabled=amp):
        for start in range(0, len(order), cfg["eval_batch"]):
            rows = order[start : start + cfg["eval_batch"]]
            batch, targets = collate(enc, rows, device)
            logits = model(**batch).logits.float()
            total += loss_fn(logits, targets).item() * len(rows)
            for i, row in zip(rows, torch.sigmoid(logits).cpu().tolist(), strict=True):
                scores[i] = row
    model.train()
    return total / len(order), scores


def run_seed(cfg: dict[str, Any], seed: int, by_split: dict[str, list], seed_dir: Path, meta: dict) -> dict:
    import torch
    import transformers
    from transformers import (
        AutoConfig,
        AutoModelForSequenceClassification,
        AutoTokenizer,
        get_linear_schedule_with_warmup,
    )

    base = resolve_base(cfg["base"])
    log = RunLog(seed_dir, {"run_name": cfg["run_name"], "model": f"seed{seed}", "status": "starting"})
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    amp = bool(cfg["amp"]) and device.type == "cuda"
    set_seed(seed)
    if device.type == "cuda":
        torch.cuda.empty_cache()
        torch.cuda.reset_peak_memory_stats()

    tokenizer = AutoTokenizer.from_pretrained(base)
    ensure_pair_format(tokenizer)
    use_types = uses_token_type_ids(AutoConfig.from_pretrained(base))
    train = encode_rows(by_split["train"], tokenizer, cfg["max_len"], use_types)
    val = encode_rows(by_split["validation"], tokenizer, cfg["max_len"], use_types)
    if not train["ids"] or not val["ids"]:
        raise ValueError("학습 묶음이나 검증 묶음이 비었습니다")

    # 중간 과제 모델의 머리(라벨 3개)는 버리고 라벨 4개짜리로 새로 만든다. 반정밀도 가중치는 .float()
    model = AutoModelForSequenceClassification.from_pretrained(
        base,
        num_labels=len(LABELS),
        problem_type="multi_label_classification",
        id2label=dict(enumerate(LABELS)),
        label2id={name: i for i, name in enumerate(LABELS)},
        ignore_mismatched_sizes=True,
    ).float()
    total_params = sum(p.numel() for p in model.parameters())
    if cfg["method"] == "head":  # 본체를 얼린다. 남는 것은 분류 머리뿐
        for param in model.base_model.parameters():
            param.requires_grad = False
    elif cfg["method"] == "lora":  # 본체의 선형층에 어댑터를 달고, 머리는 통째로 학습한다
        from peft import LoraConfig, TaskType, get_peft_model

        model = get_peft_model(
            model,
            LoraConfig(
                task_type=TaskType.SEQ_CLS,
                r=cfg["lora_r"],
                lora_alpha=cfg["lora_alpha"],
                lora_dropout=cfg["lora_dropout"],
                target_modules="all-linear",
            ),
        )
    trainable = {n: p for n, p in model.named_parameters() if p.requires_grad}
    trainable_params = sum(p.numel() for p in trainable.values())
    model.to(device).train()

    weights = pos_weights(by_split["train"], cfg["pos_weight_cap"])
    pos_weight = torch.tensor(weights, device=device)
    bce = torch.nn.BCEWithLogitsLoss(pos_weight=pos_weight)
    if cfg["loss"] == "focal":
        gamma = cfg["focal_gamma"]

        def loss_fn(logits: Any, targets: Any) -> Any:
            raw = torch.nn.functional.binary_cross_entropy_with_logits(
                logits, targets, pos_weight=pos_weight, reduction="none"
            )
            prob = torch.sigmoid(logits)
            p_t = prob * targets + (1 - prob) * (1 - targets)  # 맞는 쪽에 준 확률
            return ((1 - p_t) ** gamma * raw).mean()
    else:
        loss_fn = bce
    smoothing = cfg["label_smoothing"]
    steps_per_epoch = math.ceil(len(train["ids"]) / cfg["batch"])
    total = steps_per_epoch * cfg["epochs"]
    if cfg["max_steps"]:
        total = min(total, cfg["max_steps"])
    if cfg["layer_decay"] < 1:
        lrs = layer_lrs(list(trainable), cfg["lr"], cfg["layer_decay"])
        groups = [{"params": [p], "lr": lrs[n]} for n, p in trainable.items()]
    else:
        groups = [{"params": list(trainable.values())}]
    opt = torch.optim.AdamW(groups, lr=cfg["lr"], weight_decay=cfg["weight_decay"])
    sched = get_linear_schedule_with_warmup(opt, int(total * cfg["warmup"]), total)
    scaler = torch.amp.GradScaler(device.type, enabled=amp)
    log.update(status="running", device=str(device), amp=amp, total_steps=total)
    log.event(
        "start",
        rows=len(train["ids"]),
        val_rows=len(val["ids"]),
        pos_weight=weights,
        steps=total,
        trainable_params=trainable_params,
        total_params=total_params,
    )

    epochs: list[dict[str, Any]] = []
    best_state: dict[str, Any] | None = None
    step, started = 0, time.time()
    for epoch in range(cfg["epochs"]):
        recent: list[float] = []
        for rows in make_batches(train["lengths"], cfg["batch"], epoch_seed(seed, 0, epoch)):
            batch, targets = collate(train, rows, device)
            with torch.autocast(device.type, dtype=torch.float16, enabled=amp):
                logits = model(**batch).logits
            if smoothing:  # 학습 손실에만. 검증 손실은 0/1 그대로 잰다
                targets = smooth_target(targets, smoothing)
            loss = loss_fn(logits.float(), targets)  # 손실은 일반 정밀도로
            opt.zero_grad(set_to_none=True)
            scaler.scale(loss).backward()
            scaler.unscale_(opt)
            torch.nn.utils.clip_grad_norm_(list(trainable.values()), cfg["clip"])
            scaler.step(opt)
            scaler.update()
            sched.step()
            step += 1
            value = loss.item()
            if not math.isfinite(value):
                raise FloatingPointError(f"손실이 {value}입니다 ({step}스텝)")
            recent.append(value)
            if step >= total:
                break
        # 검증 손실은 학습 손실 종류와 상관없이 같은 자(가중 BCE)로 잰다. 실험끼리 견줄 수 있게
        val_loss, val_scores = evaluate_split(model, val, cfg, bce, device, amp)
        record = {
            "epoch": epoch + 1,
            "step": step,
            "train_loss": round(sum(recent) / len(recent), 5),
            "val_loss": round(val_loss, 5),
            "val_f1_at_0.5": f1_at_half(val_scores, val["targets"]),
        }
        epochs.append(record)
        log.update(epoch=epoch + 1, step=step, last_eval=record)
        log.event("epoch", **record)
        losses = [e["val_loss"] for e in epochs]
        if best_epoch(losses) == epoch + 1:
            best_state = {k: v.detach().cpu().clone() for k, v in model.state_dict().items()}
        if step >= total or should_stop(losses, cfg["patience"]):
            break

    assert best_state is not None
    model.load_state_dict(best_state)
    if cfg["method"] == "lora":  # 어댑터를 본체에 합쳐 보통 모델로 저장한다(판정기는 방법을 몰라도 된다)
        model = model.merge_and_unload()
    best = epochs[best_epoch([e["val_loss"] for e in epochs]) - 1]
    model_dir = seed_dir / "model"
    model.save_pretrained(model_dir)
    tokenizer.save_pretrained(model_dir)
    version = f"judge:{base_label(cfg['base'])}:{meta['data_version']}:seed{seed}"
    write_json_atomic(
        model_dir / "judge.json",
        {
            "version": version,
            "max_len": cfg["max_len"],
            "labels": list(LABELS),
            "data_sha256": meta["sha256"],
        },
    )
    result = {
        "status": "done",
        "seed": seed,
        "version": version,
        "best": best,
        "epochs": epochs,
        "stopped_early": len(epochs) < cfg["epochs"] and step < total,
        "minutes": round((time.time() - started) / 60, 2),
        "peak_gb": round(torch.cuda.max_memory_allocated() / 2**30, 3) if device.type == "cuda" else 0.0,
        "pos_weight": dict(zip(LABELS, weights, strict=True)),
        "rows": {"train": len(train["ids"]), "validation": len(val["ids"])},
        "train_groups": len({r["group_id"] for r in by_split["train"]}),
        "params": {"total": total_params, "trainable": trainable_params},
        "steps_per_epoch": steps_per_epoch,
        "skipped_too_long": {"train": train["skipped"], "validation": val["skipped"]},
        "hyperparameters": {k: cfg[k] for k in DEFAULTS if k not in ("seeds", "overwrite", "git_commit")},
        "data": meta,
        "model_dir": model_dir.relative_to(ML_ROOT).as_posix(),
        "git_commit": read_git_commit(cfg["git_commit"]),
        "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "versions": {
            "torch": torch.__version__,
            "transformers": transformers.__version__,
            "gpu": torch.cuda.get_device_name(0) if device.type == "cuda" else None,
        },
        "finished": utc_now(),
    }
    write_json_atomic(seed_dir / "result.json", result)
    log.update(status="done", best=best)
    log.event("done", best=best, minutes=result["minutes"], peak_gb=result["peak_gb"])
    del model, best_state
    if device.type == "cuda":
        torch.cuda.empty_cache()
    return result


def summarize(cfg: dict[str, Any], results: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """시드별 결과를 모은다. 평균과 표준편차는 끝난 시드만으로 낸다."""
    done = [r for r in results if r.get("status") == "done"]
    summary: dict[str, Any] = {
        "run_name": cfg["run_name"],
        "base": cfg["base"],
        "data": cfg["data"],
        "seeds": {
            str(r["seed"]): {k: r[k] for k in ("status", "best", "minutes", "model_dir", "error") if k in r}
            for r in results
        },
        "updated_iso": utc_now(),
    }
    if done:
        summary["val_loss"] = mean_std([r["best"]["val_loss"] for r in done])
        summary["val_macro_f1_at_0.5"] = mean_std([r["best"]["val_f1_at_0.5"]["macro"] for r in done])
    return summary


def main(argv: Sequence[str] | None = None) -> int:
    cfg = build_config(sys.argv[1:] if argv is None else argv)
    data_path = ML_ROOT / cfg["data"]
    rows = load_pairs(data_path)
    by_split = split_rows(rows)
    by_split["train"] = take_fraction(by_split["train"], cfg["train_fraction"])
    leaked = leaked_groups(by_split)
    if leaked:
        raise SystemExit(f"같은 초안이 두 묶음에 걸쳐 있습니다: {leaked[:5]} (모두 {len(leaked)}개)")
    meta = {
        "file": cfg["data"],
        "sha256": file_sha256(data_path),
        "data_version": data_path.parent.name,
        "rows": {name: len(items) for name, items in by_split.items()},
    }
    run_dir = artifact_dir("runs", cfg["run_name"])
    if any(run_dir.iterdir()):
        if not cfg["overwrite"]:
            raise SystemExit(f"{run_dir}에 예전 결과가 있습니다. --overwrite를 붙이거나 run-name을 바꿉니다")
        shutil.rmtree(run_dir)
        run_dir.mkdir(parents=True)

    from transformers import logging as hf_logging

    hf_logging.set_verbosity_error()
    cap = cap_gpu_memory()
    print(f"GPU 메모리 상한 {cap:.1f}GB · run {cfg['run_name']} · 데이터 {meta['rows']}", flush=True)

    results: list[dict[str, Any]] = []
    for seed in cfg["seeds"]:
        seed_dir = run_dir / f"seed{seed}"
        seed_dir.mkdir(parents=True, exist_ok=True)
        try:
            results.append(run_seed(cfg, seed, by_split, seed_dir, meta))
        except Exception as exc:  # 시드 하나가 실패해도 기록을 남기고 다음으로 간다
            import traceback

            traceback.print_exc()
            failure = {"status": "failed", "seed": seed, "error": f"{type(exc).__name__}: {exc}"[:500]}
            write_json_atomic(seed_dir / "result.json", failure)
            results.append(failure)
        write_json_atomic(run_dir / "summary.json", summarize(cfg, results))
    print(json.dumps(summarize(cfg, results), ensure_ascii=False, indent=1), flush=True)
    return 1 if any(r["status"] != "done" for r in results) else 0


if __name__ == "__main__":
    sys.exit(main())
