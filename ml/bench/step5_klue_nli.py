"""5단계: KLUE-NLI로 실제 학습을 해서 모델끼리 정확도를 비교한다.

실행: docker compose -f ml/docker-compose.yml run --rm train python bench/step5_klue_nli.py
        [모델 이름 ...] [--limit N] [--reset] [--seeds 42,43] [--all-seeds 42,43]

- KLUE-NLI: 문장 두 개의 관계(함의·중립·모순)를 맞히는 공개 시험. 학습 약 25,000쌍, 검증 3,000쌍.
- 모델마다 3에폭 학습하고, 에폭이 끝날 때마다 검증 3,000쌍으로 정확도를 잰다.
- 진행 상황을 ml/artifacts/bench/progress.json 에 계속 적는다(git이 무시하는 폴더).
  예전 대시보드(index.html)는 저장소로 옮기지 않았다.
- --limit N: 학습 데이터를 N쌍만 쓴다(스크립트가 도는지 확인하는 용도).
- --reset: 진행 기록을 지우고 다섯 모델을 모두 "대기"로 되돌린다.
"""

from __future__ import annotations

import json
import math
import os
import sys
import time
import traceback

import torch
from common import artifact_dir, cap_gpu_memory, uses_token_type_ids
from datasets import load_dataset
from transformers import (
    AutoConfig,
    AutoModelForSequenceClassification,
    AutoTokenizer,
    get_linear_schedule_with_warmup,
    logging,
)

logging.set_verbosity_error()

PLAN = [
    "klue/roberta-base",
    "beomi/KcELECTRA-base-v2022",
    "skt/A.X-Encoder-base",
    "kakaobank/kf-deberta-base",
    "klue/roberta-large",
]
EPOCHS, BATCH, MAX_LEN, WARMUP_RATIO = 3, 32, 128, 0.06
PROGRESS = str(artifact_dir("bench") / "progress.json")

args = sys.argv[1:]
RESET = "--reset" in args
LIMIT = int(args[args.index("--limit") + 1]) if "--limit" in args else None
SEEDS = [int(x) for x in args[args.index("--seeds") + 1].split(",")] if "--seeds" in args else [42]
ALL_SEEDS = (
    [int(x) for x in args[args.index("--all-seeds") + 1].split(",")] if "--all-seeds" in args else SEEDS
)
skip = {i + 1 for i, a in enumerate(args) if a in ("--limit", "--seeds", "--all-seeds")}
MODELS = [a for i, a in enumerate(args) if not a.startswith("--") and i not in skip]


# ---------------------------------------------------------------- 진행 기록
def load_state() -> dict:
    if RESET or not os.path.exists(PROGRESS):
        return {"config": {}, "models": {m: {"status": "todo"} for m in PLAN}, "order": PLAN, "log": []}
    with open(PROGRESS, encoding="utf-8") as f:
        data = json.load(f)
    for m in data["models"].values():  # 시드 하나로 돌린 예전 기록을 시드별 기록으로 옮긴다
        if "seeds" not in m and m.get("status") == "done":
            old = data.get("config", {}).get("seed", 42)
            m["seeds"] = {
                str(old): {
                    "best": m["best"],
                    "acc": m["acc"],
                    "minutes": m["minutes"],
                    "peak_gb": m["peak_gb"],
                }
            }
    return data


def save_state() -> None:
    state["updated"] = time.time()
    tmp = PROGRESS + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False)
    os.replace(tmp, PROGRESS)  # 읽는 쪽이 반쯤 쓰인 파일을 보지 않게 한 번에 바꿔치기


def log(who: str, msg: str) -> None:
    state["log"].append({"t": time.time(), "who": who, "msg": msg})
    print(f"[{who}] {msg}", flush=True)
    save_state()


state = load_state()
for _m in state["models"].values():  # 시드가 덜 찬 모델은 다시 "대기"로
    if _m.get("status") in ("done", "run") and not all(str(s) in _m.get("seeds", {}) for s in ALL_SEEDS):
        _m["status"] = "todo"
state["config"] = {
    "dataset": "KLUE-NLI",
    "epochs": EPOCHS,
    "batch": BATCH,
    "max_len": MAX_LEN,
    "seeds": ALL_SEEDS,
    "limit": LIMIT,
    "amp": True,
}
save_state()
if not MODELS:
    print("진행 기록만 초기화했다." if RESET else "모델 이름을 적어야 한다.")
    sys.exit(0)

# ---------------------------------------------------------------- 데이터
device = torch.device("cuda")
cap_gpu_memory()  # Windows 공유 메모리로 넘치지 않게

try:
    ds = load_dataset("klue", "nli")
except Exception:
    ds = load_dataset("klue/klue", "nli")
train_ds, valid_ds = ds["train"], ds["validation"]
if LIMIT:
    train_ds = train_ds.shuffle(seed=0).select(range(LIMIT))
state["config"].update({"train_pairs": len(train_ds), "valid_pairs": len(valid_ds)})
save_state()


def batches(dataset, tokenizer, use_types: bool, size: int, shuffle_seed: int | None):
    """문장 쌍을 배치로 묶어 내놓는다. 배치 안에서 가장 긴 문장에 맞춰 채운다."""
    idx = list(range(len(dataset)))
    if shuffle_seed is not None:
        g = torch.Generator().manual_seed(shuffle_seed)
        idx = torch.randperm(len(dataset), generator=g).tolist()
    for i in range(0, len(idx), size):
        rows = dataset[idx[i : i + size]]
        enc = tokenizer(
            rows["premise"],
            rows["hypothesis"],
            truncation=True,
            max_length=MAX_LEN,
            padding=True,
            return_tensors="pt",
            return_token_type_ids=use_types,
        )
        yield {k: v.to(device) for k, v in enc.items()}, torch.tensor(rows["label"], device=device)


def evaluate(model, tokenizer, use_types: bool) -> float:
    model.eval()
    correct = 0
    with torch.inference_mode(), torch.autocast("cuda", dtype=torch.float16):
        for enc, labels in batches(valid_ds, tokenizer, use_types, 128, None):
            correct += (model(**enc).logits.argmax(-1) == labels).sum().item()
    model.train()
    return correct / len(valid_ds)


# ---------------------------------------------------------------- 학습
def run(name: str, seed: int) -> None:
    m = state["models"].setdefault(name, {})
    kept = m.get("seeds", {})
    m.clear()
    m.update(
        {
            "status": "run",
            "seed": seed,
            "seeds": kept,
            "started": time.time(),
            "step": 0,
            "acc": [],
            "epoch": 0,
        }
    )
    lr = 1e-5 if "large" in name else 2e-5
    m["lr"] = lr
    log(name, f"시드 {seed} · 시작 — 학습률 {lr:g}")

    torch.manual_seed(seed)
    torch.cuda.empty_cache()
    torch.cuda.reset_peak_memory_stats()
    config = AutoConfig.from_pretrained(name)
    # RoBERTa·ModernBERT·DeBERTa는 문장 번호를 넘기지 않는다
    use_types = uses_token_type_ids(config)
    tokenizer = AutoTokenizer.from_pretrained(name)
    model = AutoModelForSequenceClassification.from_pretrained(name, num_labels=3).float().to(device)
    model.train()

    steps_per_epoch = math.ceil(len(train_ds) / BATCH)
    total_steps = steps_per_epoch * EPOCHS
    m["total"] = total_steps
    opt = torch.optim.AdamW(model.parameters(), lr=lr, weight_decay=0.01)
    sched = get_linear_schedule_with_warmup(opt, int(total_steps * WARMUP_RATIO), total_steps)
    scaler = torch.amp.GradScaler("cuda")

    step, t0, recent = 0, time.time(), []
    for epoch in range(EPOCHS):
        m["epoch"] = epoch + 1
        for enc, labels in batches(train_ds, tokenizer, use_types, BATCH, seed + epoch):
            with torch.autocast("cuda", dtype=torch.float16):
                loss = model(**enc, labels=labels).loss
            opt.zero_grad(set_to_none=True)
            scaler.scale(loss).backward()
            scaler.unscale_(opt)
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            scaler.step(opt)
            scaler.update()
            sched.step()
            step += 1
            recent = (recent + [loss.item()])[-50:]
            if step % 20 == 0 or step == total_steps:
                elapsed = time.time() - t0
                m.update(
                    {
                        "step": step,
                        "loss": sum(recent) / len(recent),
                        "elapsed": elapsed,
                        "pairs_per_s": step * BATCH / elapsed,
                        "peak_gb": torch.cuda.max_memory_allocated() / 2**30,
                    }
                )
                save_state()
        m["evaluating"] = True
        save_state()
        acc = evaluate(model, tokenizer, use_types)
        m["evaluating"] = False
        m["acc"].append(acc)
        # TODO(human): 학습한 모델을 저장한다 (파인튜닝의 6단계).
        #   쓸 수 있는 것: model.save_pretrained(폴더), tokenizer.save_pretrained(폴더)
        #   폴더 예: artifact_dir("bench", "checkpoints", f"{name.replace('/', '__')}-seed{seed}")
        #   정할 것: 에폭마다 덮어쓸지, 지금까지 가장 좋은 에폭일 때만 저장할지 (acc, m["acc"] 로 판단)
        log(
            name,
            f"시드 {seed} · 에폭 {epoch + 1}/{EPOCHS} — "
            f"검증 정확도 {acc * 100:.2f}, 손실 {m.get('loss', 0):.3f}",
        )

    m.update({"finished": time.time(), "best": max(m["acc"]), "minutes": (time.time() - m["started"]) / 60})
    m["seeds"][str(seed)] = {
        "best": m["best"],
        "acc": m["acc"],
        "minutes": m["minutes"],
        "peak_gb": m["peak_gb"],
    }
    m["status"] = "done" if all(str(s) in m["seeds"] for s in ALL_SEEDS) else "todo"
    log(
        name,
        f"시드 {seed} · 끝남 — 가장 좋은 정확도 {m['best'] * 100:.2f}, "
        f"{m['minutes']:.1f}분, 최대 메모리 {m['peak_gb']:.1f}GB",
    )
    del model, opt
    torch.cuda.empty_cache()


for name, run_seed in [(n, s) for n in MODELS for s in SEEDS]:
    try:
        run(name, run_seed)
    except Exception as exc:  # 한 모델이 실패해도 기록을 남기고 다음으로 간다
        traceback.print_exc()
        state["models"].setdefault(name, {}).update(
            {"status": "fail", "error": f"{type(exc).__name__}: {exc}"[:300]}
        )
        log(name, f"실패 — {type(exc).__name__}: {str(exc)[:120]}")
        torch.cuda.empty_cache()
