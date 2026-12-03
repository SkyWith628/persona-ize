"""중간 과제 학습: 공개 NLI 데이터로 "문장 쌍의 뜻 비교"를 먼저 가르치고 저장한다.

우리 라벨 데이터가 아직 없어서, 판정 모델 학습의 첫 단계로 인코더에게 함의·중립·모순을 가르친다.
다음 단계는 여기서 저장한 모델을 새 머리(라벨 4개)로 다시 읽어 우리 데이터로 미세조정한다.

    1단계  KorNLI 학습 (multi_nli + snli, 약 94만 쌍, 기계 번역)   기본 1에폭
    2단계  KLUE-NLI 학습 (약 2.5만 쌍, 사람이 쓴 글)                기본 3에폭, 1단계 가중치에서 이어서

`--no-stage1`로 돌리면 2단계만 하는 기준선이다. 큰 데이터의 효과는 KLUE-NLI 검증 정확도 한 줄의 차이로 본다.

실행 (저장소 맨 위에서):
    docker compose -f ml/docker-compose.yml run --rm train python train_intermediate.py \
        klue/roberta-base skt/A.X-Encoder-base beomi/KcELECTRA-base --run-name intermediate-v1
    ... --no-stage1 --run-name intermediate-v1-baseline        # 기준선
    ... --resume                                               # 끊긴 자리에서 이어서 (끝난 모델은 건너뛴다)
    ... --limit 8000 --stage2-limit 2000 --max-steps 300       # 도는지만 확인

모델 이름 뒤에 `@판`을 붙이면 그 판을 읽는다 (예: `beomi/KcELECTRA-base@v2022`).

결과물은 `ml/artifacts/runs/<run-name>/` 아래:
    summary.json                 모델별 상태와 핵심 점수
    <모델>/progress.json         지금 어디까지 왔는지 (N스텝마다 덮어쓴다)
    <모델>/log.jsonl             일어난 일을 한 줄씩 덧붙인다
    <모델>/result.json           끝난 뒤의 모든 평가 값, 설정, 데이터 판, 코드 판
    <모델>/checkpoint/state.pt   이어 돌리기용 (끝나면 지운다. --keep-checkpoint로 남긴다)
    <모델>/stage1/               1단계가 끝난 모델 (save_pretrained)
    <모델>/model/                최종 모델과 토크나이저 (save_pretrained). 다음 단계가 읽는 곳

torch·numpy·pyarrow는 함수 안에서만 불러온다. 호스트에서도 순수 로직(tests/test_intermediate.py)은 돈다.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import random
import shutil
import signal
import sys
import time
import traceback
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from common import ML_ROOT, RAW_DATA_DIR, artifact_dir, cap_gpu_memory, set_seed, uses_token_type_ids

# ---------------------------------------------------------------- 라벨
# 우리가 쓰는 번호. 저장되는 모델의 id2label도 이 순서다.
LABELS = ("entailment", "neutral", "contradiction")

# 데이터셋마다 정수 라벨이 무엇을 뜻하는지(번호 순서대로). 2026-11-27에 parquet에 박힌
# ClassLabel 이름과 견본 문장으로 확인했다. 읽을 때 parquet의 이름과 다르면 멈춘다.
SOURCE_LABEL_NAMES: dict[str, tuple[str, ...]] = {
    "kor_nli": ("entailment", "neutral", "contradiction"),
    "klue": ("entailment", "neutral", "contradiction"),
}

# 쓰임새 → (raw/ 아래 폴더, 파일)
DATA_FILES: dict[str, list[tuple[str, str]]] = {
    "stage1_train": [("kor_nli", "multi_nli-train.parquet"), ("kor_nli", "snli-train.parquet")],
    "stage2_train": [("klue", "nli-train.parquet")],
    "klue_val": [("klue", "nli-validation.parquet")],
    "xnli_val": [("kor_nli", "xnli-validation.parquet")],
    "xnli_test": [("kor_nli", "xnli-test.parquet")],
}
EVAL_SETS = ("klue_val", "xnli_val", "xnli_test")
PRIMARY_EVAL = "klue_val"


def label_remap(source_names: Sequence[str]) -> list[int]:
    """원본의 라벨 번호 → 우리 번호. `remap[원본 번호]`가 우리 번호다. 모르는 이름이 있으면 멈춘다."""
    if sorted(source_names) != sorted(LABELS):
        raise ValueError(f"라벨 이름이 {list(LABELS)}와 다릅니다: {list(source_names)}")
    return [LABELS.index(name) for name in source_names]


def unify_labels(values: Sequence[Any], source_names: Sequence[str]) -> tuple[list[int], list[int]]:
    """원본 라벨들을 우리 번호로 바꾼다. (남긴 행 번호, 우리 번호 라벨)을 돌려준다.

    라벨이 없는 행(None, -1 같은 범위 밖 값)은 버린다. SNLI 원본에는 그런 행이 있다.
    """
    remap = label_remap(source_names)
    kept: list[int] = []
    labels: list[int] = []
    for i, value in enumerate(values):
        if isinstance(value, int) and not isinstance(value, bool) and 0 <= value < len(remap):
            kept.append(i)
            labels.append(remap[value])
    return kept, labels


def parquet_label_names(huggingface_meta: bytes | str | None) -> list[str] | None:
    """parquet 스키마의 `huggingface` 메타데이터에서 label 열의 ClassLabel 이름을 꺼낸다. 없으면 None."""
    if not huggingface_meta:
        return None
    try:
        info = json.loads(huggingface_meta)
    except (ValueError, TypeError):
        return None
    label = info.get("info", {}).get("features", {}).get("label")
    if isinstance(label, dict) and isinstance(label.get("names"), list):
        return [str(n) for n in label["names"]]
    return None


def check_label_names(dataset: str, file: str, found: Sequence[str] | None) -> tuple[str, ...]:
    """우리가 적어 둔 라벨 순서와 파일에 박힌 순서가 같은지 본다. 다르면 멈춘다."""
    declared = SOURCE_LABEL_NAMES[dataset]
    if found is not None and tuple(found) != declared:
        raise ValueError(
            f"{dataset}/{file}: 라벨 순서가 적어 둔 것과 다릅니다. 파일 {list(found)}, 코드 {list(declared)}"
        )
    return declared


def pick_subset(n: int, limit: int | None, seed: int) -> list[int] | None:
    """n개 중 limit개를 시드로 고른다(오름차순). 줄일 필요가 없으면 None."""
    if limit is None or limit <= 0 or limit >= n:
        return None
    return sorted(random.Random(seed).sample(range(n), limit))


# ---------------------------------------------------------------- 설정
DEFAULTS: dict[str, Any] = {
    "models": [],
    "run_name": None,  # 비우면 intermediate / intermediate-no-stage1
    "stage1": True,
    "stage2": True,
    "stage1_epochs": 1,
    "stage2_epochs": 3,
    "batch": 32,
    "eval_batch": 128,
    "max_len": 128,
    "lr": None,  # 비우면 모델 이름에 large가 있으면 1e-5, 아니면 2e-5
    "warmup": 0.06,
    "weight_decay": 0.01,
    "clip": 1.0,
    "seed": 42,
    "bucket_batches": 50,  # 1단계에서 배치 50개 분량씩 길이순으로 묶는다. 0이면 묶지 않는다
    "limit": None,  # 1단계 학습 쌍 수 (확인용)
    "stage2_limit": None,  # 2단계 학습 쌍 수 (확인용)
    "eval_limit": None,  # 평가 묶음마다 쌍 수 (확인용)
    "max_steps": None,  # 단계마다 스텝 상한 (확인용)
    "log_every": 100,
    "eval_every": 2000,  # 1단계 도중 KLUE-NLI 검증을 재는 간격
    "save_every": 5000,  # 체크포인트 간격
    "resume": False,
    "overwrite": False,
    "keep_checkpoint": False,
    "amp": True,
    "git_commit": None,
}

# 이어 돌릴 때 달라지면 안 되는 값들. 체크포인트에 같이 적어 두고 견준다.
FINGERPRINT_KEYS = (
    "stage1",
    "stage2",
    "stage1_epochs",
    "stage2_epochs",
    "batch",
    "max_len",
    "warmup",
    "weight_decay",
    "clip",
    "seed",
    "bucket_batches",
    "limit",
    "stage2_limit",
    "max_steps",
    "amp",
)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="중간 과제 학습 (KorNLI → KLUE-NLI)")
    p.add_argument("models", nargs="*", help="허브 모델 이름. 여러 개면 차례로 돌린다. 이름@판 가능")
    p.add_argument("--config", help="기본값을 담은 JSON (configs/intermediate-*.json). 명령줄이 이긴다")
    p.add_argument("--run-name")
    p.add_argument("--stage1", action=argparse.BooleanOptionalAction, help="1단계(KorNLI)를 돌릴지")
    p.add_argument("--stage2", action=argparse.BooleanOptionalAction, help="2단계(KLUE-NLI)를 돌릴지")
    p.add_argument("--stage1-epochs", type=int)
    p.add_argument("--stage2-epochs", type=int)
    p.add_argument("--batch", type=int)
    p.add_argument("--eval-batch", type=int)
    p.add_argument("--max-len", type=int)
    p.add_argument("--lr", type=float, help="모든 모델에 같은 학습률. 비우면 large는 1e-5, 나머지는 2e-5")
    p.add_argument("--warmup", type=float, help="단계마다 앞쪽 워밍업 비율")
    p.add_argument("--weight-decay", type=float)
    p.add_argument("--clip", type=float, help="기울기 크기 상한")
    p.add_argument("--seed", type=int)
    p.add_argument("--bucket-batches", type=int, help="1단계 길이 묶음 크기(배치 수). 0이면 끈다")
    p.add_argument("--limit", type=int, help="1단계 학습 쌍 수를 줄인다")
    p.add_argument("--stage2-limit", type=int, help="2단계 학습 쌍 수를 줄인다")
    p.add_argument("--eval-limit", type=int, help="평가 묶음마다 쌍 수를 줄인다")
    p.add_argument("--max-steps", type=int, help="단계마다 스텝 상한")
    p.add_argument("--log-every", type=int)
    p.add_argument("--eval-every", type=int)
    p.add_argument("--save-every", type=int)
    p.add_argument("--resume", action=argparse.BooleanOptionalAction, help="체크포인트에서 이어서")
    p.add_argument("--overwrite", action=argparse.BooleanOptionalAction, help="있던 결과를 지우고 새로")
    p.add_argument("--keep-checkpoint", action=argparse.BooleanOptionalAction)
    p.add_argument("--amp", action=argparse.BooleanOptionalAction, help="혼합 정밀도")
    p.add_argument("--git-commit", help="코드 판. 비우면 환경변수 GIT_COMMIT, 그다음 ../.git")
    return p


def build_config(argv: Sequence[str]) -> dict[str, Any]:
    """기본값 ← 설정 파일 ← 명령줄 순서로 덮어쓴 설정을 돌려준다."""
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
    for key, value in args.items():
        if value is None or (key == "models" and not value):
            continue
        cfg[key] = value
    return validate_config(cfg)


def validate_config(cfg: dict[str, Any]) -> dict[str, Any]:
    if not cfg["models"]:
        raise SystemExit("모델 이름을 하나 이상 적어야 합니다")
    if len(set(cfg["models"])) != len(cfg["models"]):
        raise SystemExit("같은 모델이 두 번 들어 있습니다")
    if not cfg["stage1"] and not cfg["stage2"]:
        raise SystemExit("두 단계를 모두 끄면 할 일이 없습니다")
    if cfg["resume"] and cfg["overwrite"]:
        raise SystemExit("--resume과 --overwrite는 같이 쓸 수 없습니다")
    for key in ("stage1_epochs", "stage2_epochs", "batch", "eval_batch", "max_len"):
        if cfg[key] < 1:
            raise SystemExit(f"{key}는 1 이상이어야 합니다")
    for key in ("log_every", "eval_every", "save_every"):
        if cfg[key] < 1:
            raise SystemExit(f"{key}는 1 이상이어야 합니다")
    if not 0 <= cfg["warmup"] < 1:
        raise SystemExit("warmup은 0 이상 1 미만입니다")
    if cfg["run_name"] is None:
        cfg["run_name"] = "intermediate" if cfg["stage1"] else "intermediate-no-stage1"
    if any(c in cfg["run_name"] for c in '/\\:*?"<>| '):
        raise SystemExit("run-name에는 폴더 이름에 못 쓰는 글자를 넣을 수 없습니다")
    return cfg


PROBE_PAIR = ("넵 내일까지 보내드릴게요", "알겠습니다.")


def pair_format(special_mask: Sequence[int]) -> str:
    """문장 쌍을 토큰으로 바꾼 결과에 특수 토큰이 어떻게 붙었는지. special_mask는 특수 토큰 자리만 1이다.

    "ok"       앞·뒤에 하나씩, 문장 사이에 하나 이상 (`[CLS] a [SEP] b [SEP]`, `<s> a </s> b </s>` 등)
    "none"     하나도 없다
    "partial"  그 밖 (일부만 붙는다)

    어떤 토큰인지는 따지지 않는다. A.X Encoder는 `<cls>`·`<sep>`이 따로 있어도 `<s>`·`</s>`를 쓴다.
    """
    mask = list(special_mask)
    if not any(mask):
        return "none"
    if len(mask) >= 3 and mask[0] and mask[-1] and sum(mask) >= 3:
        return "ok"
    return "partial"


def probe_pair(tokenizer: Any) -> tuple[list[int], str]:
    enc = tokenizer(*PROBE_PAIR, return_special_tokens_mask=True)
    return list(enc["input_ids"]), pair_format(enc["special_tokens_mask"])


def ensure_pair_format(tokenizer: Any) -> bool:
    """문장 쌍에 특수 토큰을 하나도 안 붙이는 토크나이저를 `[CLS] a [SEP] b [SEP]`로 고친다. 고쳤으면 True.

    `beomi/KcELECTRA-base`의 main(v2023)이 그렇다. 허브의 tokenizer.json에 후처리 단계가 비어 있어서
    (post_processor: null) 그대로 쓰면 [CLS]도 문장 사이 [SEP]도 없이 들어간다. 고친 설정은
    save_pretrained로 같이 저장되므로 다음 단계가 저장된 폴더에서 읽으면 따로 손댈 것이 없다.
    이미 제 방식대로 붙이는 토크나이저는 건드리지 않는다.
    """
    shape = probe_pair(tokenizer)[1]
    if shape == "ok":
        return False
    cls, sep = tokenizer.cls_token, tokenizer.sep_token
    if shape != "none" or cls is None or sep is None or not getattr(tokenizer, "is_fast", False):
        raise ValueError(
            f"토크나이저가 문장 쌍에 특수 토큰을 붙이는 모양이 낯섭니다({shape}). 직접 확인해야 합니다"
        )
    from tokenizers.processors import TemplateProcessing

    tokenizer.backend_tokenizer.post_processor = TemplateProcessing(
        single=f"{cls} $A {sep}",
        pair=f"{cls} $A {sep} $B:1 {sep}:1",
        special_tokens=[(cls, tokenizer.cls_token_id), (sep, tokenizer.sep_token_id)],
    )
    if probe_pair(tokenizer)[1] != "ok":
        raise ValueError("토크나이저에 [CLS]·[SEP]를 붙이도록 고쳤지만 결과가 그대로입니다")
    return True


def split_model_spec(spec: str) -> tuple[str, str | None]:
    """`이름@판` → (이름, 판). 판이 없으면 None."""
    name, _, revision = spec.partition("@")
    return name, (revision or None)


def model_slug(spec: str) -> str:
    """모델 이름을 폴더 이름으로. `skt/A.X-Encoder-base` → `skt__A.X-Encoder-base`."""
    return spec.replace("/", "__").replace("@", "--")


def default_lr(model_name: str) -> float:
    """측정 때와 같은 규칙: large는 1e-5, 나머지는 2e-5."""
    return 1e-5 if "large" in model_name.lower() else 2e-5


def resolve_lr(cfg: dict[str, Any], model_name: str) -> float:
    return float(cfg["lr"]) if cfg["lr"] is not None else default_lr(model_name)


def fingerprint(cfg: dict[str, Any], spec: str, lr: float) -> dict[str, Any]:
    fp = {k: cfg[k] for k in FINGERPRINT_KEYS}
    fp.update({"model": spec, "lr": lr})
    return fp


def fingerprint_diff(saved: dict[str, Any], now: dict[str, Any]) -> list[str]:
    """체크포인트를 만들 때와 지금의 설정이 다른 항목 이름."""
    return sorted(k for k in set(saved) | set(now) if saved.get(k) != now.get(k))


# ---------------------------------------------------------------- 스텝 계산 (이어 돌리기·남은 시간)
def stage_plan(cfg: dict[str, Any], n_stage1: int, n_stage2: int) -> list[dict[str, Any]]:
    """돌릴 단계들. 단계마다 에폭당 스텝 수와 전체 스텝 수(상한 적용)를 계산한다."""
    plan = []
    for name, enabled, epochs, rows in (
        ("stage1", cfg["stage1"], cfg["stage1_epochs"], n_stage1),
        ("stage2", cfg["stage2"], cfg["stage2_epochs"], n_stage2),
    ):
        if not enabled:
            continue
        if rows < 1:
            raise ValueError(f"{name}: 학습할 쌍이 없습니다")
        per_epoch = math.ceil(rows / cfg["batch"])
        total = per_epoch * epochs
        if cfg["max_steps"]:
            total = min(total, cfg["max_steps"])
        plan.append(
            {"name": name, "epochs": epochs, "rows": rows, "steps_per_epoch": per_epoch, "total_steps": total}
        )
    return plan


def locate(stage_step: int, steps_per_epoch: int) -> tuple[int, int]:
    """단계 안에서 끝낸 스텝 수 → (지금 에폭 번호(0부터), 그 에폭에서 이미 끝낸 배치 수)."""
    return stage_step // steps_per_epoch, stage_step % steps_per_epoch


def remaining_steps(plan: list[dict[str, Any]], stage_index: int, stage_step: int) -> int:
    """지금 자리에서 이 모델이 끝날 때까지 남은 스텝."""
    left = plan[stage_index]["total_steps"] - stage_step
    return left + sum(st["total_steps"] for st in plan[stage_index + 1 :])


def done_steps(plan: list[dict[str, Any]], stage_index: int, stage_step: int) -> int:
    return sum(st["total_steps"] for st in plan[:stage_index]) + stage_step


def eta_seconds(session_steps: int, session_seconds: float, steps_left: int) -> float | None:
    """이번 실행에서 잰 속도로 남은 시간을 어림한다. 아직 잰 게 없으면 None.

    이어 돌린 경우 예전 실행의 시간은 섞지 않는다(그때와 지금의 속도가 다를 수 있다).
    """
    if steps_left <= 0:
        return 0.0
    if session_steps <= 0 or session_seconds <= 0:
        return None
    return steps_left * session_seconds / session_steps


def is_epoch_end(stage_step: int, stage: dict[str, Any]) -> bool:
    return stage_step % stage["steps_per_epoch"] == 0 or stage_step >= stage["total_steps"]


def resume_position(meta: dict[str, Any] | None, plan: list[dict[str, Any]]) -> tuple[int, int]:
    """체크포인트의 기록 → (이어서 시작할 단계 번호, 그 단계에서 끝낸 스텝). 기록이 없으면 (0, 0)."""
    if not meta:
        return 0, 0
    names = [st["name"] for st in plan]
    if meta["stage"] not in names:
        raise ValueError(f"체크포인트의 단계({meta['stage']})가 지금 계획({names})에 없습니다")
    index = names.index(meta["stage"])
    step = int(meta["stage_step"])
    if not 0 <= step <= plan[index]["total_steps"]:
        raise ValueError(f"체크포인트의 스텝({step})이 계획({plan[index]['total_steps']}) 밖입니다")
    if step == plan[index]["total_steps"] and index + 1 < len(plan):
        return index + 1, 0  # 단계가 끝난 자리에서 저장된 것
    return index, step


def epoch_seed(seed: int, stage_index: int, epoch: int) -> int:
    """에폭마다 섞는 순서를 정하는 시드. 이어 돌릴 때 같은 순서를 다시 만든다."""
    return seed * 10_000 + stage_index * 1_000 + epoch


def make_batches(
    lengths: Sequence[int], batch_size: int, seed: int, bucket_batches: int = 0
) -> list[list[int]]:
    """행 번호를 섞어 배치로 나눈다. 같은 인자면 언제나 같은 결과다.

    bucket_batches > 0이면 섞은 뒤 (배치 × bucket_batches)개씩 끊어 그 안에서 길이순으로 줄 세우고,
    배치를 만든 다음 배치 순서를 다시 섞는다. 비슷한 길이끼리 묶여 채우는 자리가 줄어든다.
    """
    order = list(range(len(lengths)))
    rng = random.Random(seed)
    rng.shuffle(order)
    if bucket_batches <= 0:
        return [order[i : i + batch_size] for i in range(0, len(order), batch_size)]
    pool = batch_size * bucket_batches
    batches: list[list[int]] = []
    for i in range(0, len(order), pool):
        chunk = sorted(order[i : i + pool], key=lengths.__getitem__)
        batches.extend(chunk[j : j + batch_size] for j in range(0, len(chunk), batch_size))
    rng.shuffle(batches)
    return batches


def summarize_evals(evals: list[dict[str, Any]]) -> dict[str, Any]:
    """평가 기록에서 견줄 숫자만 뽑는다 (KLUE-NLI 검증 정확도 위주)."""
    full = [e for e in evals if e.get("kind") in ("stage_end", "epoch_end")]
    out: dict[str, Any] = {}
    s1 = [e for e in full if e["stage"] == "stage1" and e["kind"] == "stage_end"]
    if s1:
        out["after_stage1"] = s1[-1]["acc"]
    s2 = [e for e in full if e["stage"] == "stage2"]
    if s2:
        out["stage2_epochs_klue_val"] = [e["acc"].get(PRIMARY_EVAL) for e in s2]
        best = max(s2, key=lambda e: e["acc"].get(PRIMARY_EVAL, -1.0))
        out["best_klue_val"] = best["acc"].get(PRIMARY_EVAL)
        out["best_epoch"] = best.get("epoch")
    if full:
        out["final"] = full[-1]["acc"]
    return out


# ---------------------------------------------------------------- 기록
def utc_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def write_json_atomic(path: Path, data: Any) -> bool:
    """임시 파일에 쓰고 바꿔치기한다. 읽는 쪽이 파일을 잡고 있어 실패하면 몇 번 다시 해 보고 넘어간다."""
    tmp = path.with_name(path.name + ".tmp")
    for attempt in range(5):
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=1)
            os.replace(tmp, path)
            return True
        except OSError:
            time.sleep(0.2 * (attempt + 1))
    return False


class RunLog:
    """모델 하나의 progress.json(덮어쓰기)과 log.jsonl(덧붙이기)."""

    def __init__(self, directory: Path, base: dict[str, Any]) -> None:
        self.dir = directory
        self.progress: dict[str, Any] = dict(base)

    def update(self, **fields: Any) -> None:
        self.progress.update(fields)
        self.progress["updated"] = time.time()
        self.progress["updated_iso"] = utc_now()
        write_json_atomic(self.dir / "progress.json", self.progress)

    def event(self, event: str, **fields: Any) -> None:
        line = {"t": round(time.time(), 2), "event": event, **fields}
        try:
            with open(self.dir / "log.jsonl", "a", encoding="utf-8") as f:
                f.write(json.dumps(line, ensure_ascii=False) + "\n")
        except OSError:
            pass
        print(
            f"[{self.progress.get('model', '?')}] {event} {json.dumps(fields, ensure_ascii=False)}",
            flush=True,
        )


def read_git_commit(explicit: str | None) -> str:
    """코드 판. 컨테이너에는 .git이 없으니 보통 --git-commit이나 환경변수 GIT_COMMIT으로 받는다."""
    if explicit:
        return explicit
    if os.environ.get("GIT_COMMIT"):
        return os.environ["GIT_COMMIT"]
    git_dir = ML_ROOT.parent / ".git"
    try:
        head = (git_dir / "HEAD").read_text(encoding="utf-8").strip()
        if not head.startswith("ref: "):
            return head
        ref = head[5:]
        ref_file = git_dir / ref
        if ref_file.exists():
            return ref_file.read_text(encoding="utf-8").strip()
        for line in (git_dir / "packed-refs").read_text(encoding="utf-8").splitlines():
            if line.endswith(" " + ref):
                return line.split(" ")[0]
    except OSError:
        pass
    return "unknown"


def data_provenance(used_rows: dict[str, int]) -> dict[str, Any]:
    """쓴 데이터 파일의 이름과 판(manifest.json에서)."""
    out: dict[str, Any] = {}
    for dataset in sorted({d for files in DATA_FILES.values() for d, _ in files}):
        try:
            manifest = json.loads((RAW_DATA_DIR / dataset / "manifest.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            manifest = {}
        wanted = {f for files in DATA_FILES.values() for d, f in files if d == dataset}
        out[dataset] = {
            "url": manifest.get("url"),
            "revision": manifest.get("revision"),
            "parquet_revision": manifest.get("parquet_revision"),
            "downloaded": manifest.get("downloaded"),
            "label_names": list(SOURCE_LABEL_NAMES[dataset]),
            "files": [
                {"file": f["file"], "rows": f.get("rows"), "bytes": f.get("bytes")}
                for f in manifest.get("files", [])
                if f.get("file") in wanted
            ],
        }
    out["rows_used"] = used_rows
    return out


# ---------------------------------------------------------------- 데이터 (pyarrow, numpy)
def read_pairs(role: str, limit: int | None, seed: int) -> dict[str, Any]:
    """쓰임새 하나의 parquet들을 읽어 라벨을 우리 번호로 맞춘 문장 쌍을 돌려준다."""
    import pyarrow.parquet as pq

    premises: list[str] = []
    hypotheses: list[str] = []
    labels: list[int] = []
    dropped = 0
    for dataset, file in DATA_FILES[role]:
        table = pq.read_table(RAW_DATA_DIR / dataset / file, columns=["premise", "hypothesis", "label"])
        found = parquet_label_names((table.schema.metadata or {}).get(b"huggingface"))
        names = check_label_names(dataset, file, found)
        p, h = table.column("premise").to_pylist(), table.column("hypothesis").to_pylist()
        kept, unified = unify_labels(table.column("label").to_pylist(), names)
        for i, label in zip(kept, unified, strict=True):
            if p[i] and h[i]:  # 빈 글은 버린다
                premises.append(p[i])
                hypotheses.append(h[i])
                labels.append(label)
        dropped += table.num_rows - len(kept)
    total = len(labels)
    subset = pick_subset(total, limit, seed)
    if subset is not None:
        premises = [premises[i] for i in subset]
        hypotheses = [hypotheses[i] for i in subset]
        labels = [labels[i] for i in subset]
    return {
        "premise": premises,
        "hypothesis": hypotheses,
        "label": labels,
        "rows_in_files": total,
        "dropped": dropped,
    }


def encode_pairs(pairs: dict[str, Any], tokenizer: Any, max_len: int, use_types: bool) -> dict[str, Any]:
    """문장 쌍을 미리 토큰으로 바꿔 한 줄 배열에 이어 붙여 둔다(채우기는 배치를 만들 때)."""
    import numpy as np

    flat_ids: list[Any] = []
    flat_types: list[Any] = []
    lengths: list[int] = []
    chunk = 20_000
    for i in range(0, len(pairs["label"]), chunk):
        enc = tokenizer(
            pairs["premise"][i : i + chunk],
            pairs["hypothesis"][i : i + chunk],
            truncation=True,
            max_length=max_len,
            return_token_type_ids=use_types,
            return_attention_mask=False,
        )
        ids = enc["input_ids"]
        lengths.extend(len(x) for x in ids)
        flat_ids.append(np.fromiter((t for x in ids for t in x), dtype=np.int32))
        if use_types:
            flat_types.append(np.fromiter((t for x in enc["token_type_ids"] for t in x), dtype=np.int8))
    lens = np.asarray(lengths, dtype=np.int64)
    offsets = np.concatenate([[0], np.cumsum(lens)])
    return {
        "ids": np.concatenate(flat_ids),
        "types": np.concatenate(flat_types) if use_types else None,
        "offsets": offsets,
        "lengths": lengths,
        "labels": np.asarray(pairs["label"], dtype=np.int64),
        "pad_id": tokenizer.pad_token_id,
    }


def collate(enc: dict[str, Any], rows: Sequence[int], device: Any) -> tuple[dict[str, Any], Any]:
    """행 번호들 → 배치. 배치 안에서 가장 긴 것에 맞춰 채운다."""
    import numpy as np
    import torch

    width = max(enc["lengths"][i] for i in rows)
    ids = np.full((len(rows), width), enc["pad_id"], dtype=np.int64)
    mask = np.zeros((len(rows), width), dtype=np.int64)
    types = np.zeros((len(rows), width), dtype=np.int64) if enc["types"] is not None else None
    for r, i in enumerate(rows):
        start, n = enc["offsets"][i], enc["lengths"][i]
        ids[r, :n] = enc["ids"][start : start + n]
        mask[r, :n] = 1
        if types is not None:
            types[r, :n] = enc["types"][start : start + n]
    batch = {
        "input_ids": torch.from_numpy(ids).to(device),
        "attention_mask": torch.from_numpy(mask).to(device),
    }
    if types is not None:
        batch["token_type_ids"] = torch.from_numpy(types).to(device)
    labels = torch.from_numpy(enc["labels"][np.asarray(rows)]).to(device)
    return batch, labels


# ---------------------------------------------------------------- 학습 (torch)
class StopRequested(Exception):  # noqa: N818 — 오류가 아니라 멈춤 신호
    """Ctrl+C나 docker stop을 받았다. 체크포인트를 남기고 끝낸다."""


class Trainer:
    """모델 하나를 처음부터 끝까지(또는 체크포인트에서 이어서) 돌린다."""

    def __init__(
        self, cfg: dict[str, Any], spec: str, run_dir: Path, raw: dict[str, dict[str, Any]], stop: dict
    ):
        self.cfg, self.spec, self.raw, self.stop = cfg, spec, raw, stop
        self.name, self.revision = split_model_spec(spec)
        self.lr = resolve_lr(cfg, self.name)
        self.dir = run_dir / model_slug(spec)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.ckpt_path = self.dir / "checkpoint" / "state.pt"
        self.log = RunLog(self.dir, {"run_name": cfg["run_name"], "model": spec, "status": "starting"})
        self.evals: list[dict[str, Any]] = []
        self.prior_elapsed = 0.0  # 예전 실행들에서 쓴 시간
        self.session_start = time.time()
        self.train_start = time.time()  # 준비(모델 읽기·토큰화)가 끝난 때로 다시 맞춘다
        self.session_steps = 0
        self.first_loss: float | None = None
        self.recent: list[float] = []
        self.save_seconds: list[float] = []
        self.paused = 0.0  # 이번 실행에서 평가와 체크포인트 저장에 쓴 시간

    # -------------------------------------------------- 준비
    def setup(self) -> None:
        import torch
        from transformers import AutoConfig, AutoModelForSequenceClassification, AutoTokenizer

        cfg = self.cfg
        self.device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
        self.amp = bool(cfg["amp"]) and self.device.type == "cuda"
        set_seed(cfg["seed"])
        if self.device.type == "cuda":
            torch.cuda.empty_cache()
            torch.cuda.reset_peak_memory_stats()

        config = AutoConfig.from_pretrained(self.name, revision=self.revision)
        self.use_types = uses_token_type_ids(config)  # RoBERTa·ModernBERT·DeBERTa는 문장 번호를 넘기지 않는다
        self.tokenizer = AutoTokenizer.from_pretrained(self.name, revision=self.revision)
        if self.tokenizer.pad_token_id is None:
            raise ValueError("토크나이저에 채움 토큰이 없습니다")
        self.tokenizer_fixed = ensure_pair_format(self.tokenizer)
        self.probe_ids = probe_pair(self.tokenizer)[0]
        if self.tokenizer_fixed:
            self.log.event("tokenizer_fixed", note="문장 쌍에 [CLS]·[SEP]를 붙이도록 후처리를 넣었다")

        t0 = time.time()
        self.data: dict[str, dict[str, Any]] = {}
        wanted = [r for r, on in (("stage1_train", cfg["stage1"]), ("stage2_train", cfg["stage2"])) if on]
        for role in [*wanted, *EVAL_SETS]:
            self.data[role] = encode_pairs(self.raw[role], self.tokenizer, cfg["max_len"], self.use_types)
        self.log.event(
            "tokenized",
            seconds=round(time.time() - t0, 1),
            rows={r: len(d["lengths"]) for r, d in self.data.items()},
        )

        n1 = len(self.data["stage1_train"]["lengths"]) if cfg["stage1"] else 0
        n2 = len(self.data["stage2_train"]["lengths"]) if cfg["stage2"] else 0
        self.plan = stage_plan(cfg, n1, n2)
        self.fp = fingerprint(cfg, self.spec, self.lr)

        state = None
        if cfg["resume"] and self.ckpt_path.exists():
            state = torch.load(self.ckpt_path, map_location="cpu", weights_only=True)
            diff = fingerprint_diff(state["meta"]["fingerprint"], self.fp)
            if diff:
                raise ValueError(
                    f"체크포인트를 만들 때와 설정이 다릅니다: {diff}. 같은 설정으로 돌리거나 --overwrite"
                )
        # 반정밀도로 저장된 가중치(A.X Encoder)도 일반 정밀도로 올린다 → .float()
        model = AutoModelForSequenceClassification.from_pretrained(
            self.name,
            revision=self.revision,
            num_labels=len(LABELS),
            id2label=dict(enumerate(LABELS)),
            label2id={name: i for i, name in enumerate(LABELS)},
        ).float()
        self.stage_index, self.stage_step = 0, 0
        self.pending_optim: dict[str, Any] | None = None
        if state is not None:
            meta = state["meta"]
            model.load_state_dict(state["model"])
            self.stage_index, self.stage_step = resume_position(meta, self.plan)
            self.evals = meta["evals"]
            self.prior_elapsed = float(meta["elapsed"])
            self.first_loss = meta.get("first_loss")
            self.recent = list(meta.get("recent", []))
            if self.stage_step > 0 and "optimizer" in state:
                self.pending_optim = {k: state[k] for k in ("optimizer", "scheduler", "scaler")}
            self.log.event(
                "resumed",
                stage=self.plan[self.stage_index]["name"],
                stage_step=self.stage_step,
                elapsed=round(self.prior_elapsed),
            )
        del state
        self.model = model.to(self.device)
        self.model.train()
        self.train_start = time.time()
        self.log.update(
            status="running",
            lr=self.lr,
            device=str(self.device),
            amp=self.amp,
            plan=self.plan,
            overall_total=sum(st["total_steps"] for st in self.plan),
            resumed=bool(self.prior_elapsed),
        )
        self.log.event("start", lr=self.lr, plan=self.plan, token_type_ids=self.use_types, amp=self.amp)

    # -------------------------------------------------- 평가
    def evaluate(self, roles: Sequence[str]) -> dict[str, float]:
        import torch

        self.model.eval()
        out: dict[str, float] = {}
        with torch.inference_mode(), torch.autocast(self.device.type, dtype=torch.float16, enabled=self.amp):
            for role in roles:
                enc = self.data[role]
                order = sorted(range(len(enc["lengths"])), key=enc["lengths"].__getitem__, reverse=True)
                correct = 0
                for i in range(0, len(order), self.cfg["eval_batch"]):
                    batch, labels = collate(enc, order[i : i + self.cfg["eval_batch"]], self.device)
                    correct += (self.model(**batch).logits.argmax(-1) == labels).sum().item()
                out[role] = correct / len(order)
        self.model.train()
        return out

    def record_eval(
        self, kind: str, stage: dict[str, Any], roles: Sequence[str], epoch: int | None = None
    ) -> None:
        t0 = time.time()
        self.log.update(evaluating=True)
        acc = self.evaluate(roles)
        record = {
            "kind": kind,
            "stage": stage["name"],
            "stage_step": self.stage_step,
            "epoch": epoch,
            "acc": {k: round(v, 6) for k, v in acc.items()},
            "loss": self.mean_loss(),
            "elapsed": round(self.elapsed(), 1),
        }
        self.evals.append(record)
        self.paused += time.time() - t0
        self.log.update(evaluating=False, last_eval=record)
        self.log.event("eval", **record, seconds=round(time.time() - t0, 1))

    # -------------------------------------------------- 시간·기록
    def train_speed(self) -> float | None:
        """평가·저장 시간을 뺀 학습 속도(스텝/초). 이번 실행에서 잰 것."""
        seconds = time.time() - self.train_start - self.paused
        return round(self.session_steps / seconds, 3) if self.session_steps and seconds > 0 else None

    def elapsed(self) -> float:
        return self.prior_elapsed + (time.time() - self.session_start)

    def mean_loss(self) -> float | None:
        return round(sum(self.recent) / len(self.recent), 5) if self.recent else None

    def peak_gb(self) -> float:
        import torch

        return round(torch.cuda.max_memory_allocated() / 2**30, 3) if self.device.type == "cuda" else 0.0

    def report(self, stage: dict[str, Any], lr_now: float, to_log: bool) -> None:
        session = time.time() - self.train_start
        left = remaining_steps(self.plan, self.stage_index, self.stage_step)
        eta = eta_seconds(self.session_steps, session, left)
        fields = {
            "stage": stage["name"],
            "stage_step": self.stage_step,
            "stage_total": stage["total_steps"],
            "epoch": min(
                locate(max(self.stage_step - 1, 0), stage["steps_per_epoch"])[0] + 1, stage["epochs"]
            ),
            "epochs": stage["epochs"],
            "overall_step": done_steps(self.plan, self.stage_index, self.stage_step),
            "loss": self.mean_loss(),
            "first_loss": self.first_loss,
            "lr_now": lr_now,
            "elapsed": round(self.elapsed(), 1),
            "eta": None if eta is None else round(eta, 1),
            "steps_per_s": self.train_speed(),
            "peak_gb": self.peak_gb(),
        }
        self.log.update(**fields)
        if to_log:
            keys = (
                "stage",
                "stage_step",
                "stage_total",
                "loss",
                "lr_now",
                "elapsed",
                "eta",
                "steps_per_s",
                "peak_gb",
            )
            self.log.event("train", **{k: fields[k] for k in keys})

    # -------------------------------------------------- 체크포인트
    def save_checkpoint(self, stage: dict[str, Any], optim: dict[str, Any] | None, reason: str) -> None:
        import torch

        t0 = time.time()
        meta = {
            "fingerprint": self.fp,
            "stage": stage["name"],
            "stage_step": self.stage_step,
            "evals": self.evals,
            "elapsed": self.elapsed(),
            "first_loss": self.first_loss,
            "recent": self.recent,
        }
        state: dict[str, Any] = {"meta": meta, "model": self.model.state_dict()}
        if optim is not None:
            state.update({k: v.state_dict() for k, v in optim.items()})
        self.ckpt_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.ckpt_path.with_name("state.pt.tmp")
        torch.save(state, tmp)
        os.replace(tmp, self.ckpt_path)  # 반쯤 쓰인 체크포인트가 남지 않게 한 번에 바꿔치기
        info = {k: meta[k] for k in ("stage", "stage_step", "elapsed")}
        write_json_atomic(
            self.ckpt_path.with_name("meta.json"), {**info, "fingerprint": self.fp, "saved": time.time()}
        )
        self.save_seconds.append(time.time() - t0)
        self.paused += time.time() - t0
        self.log.event("checkpoint", reason=reason, **info, seconds=round(time.time() - t0, 1))

    def save_model(self, folder: str) -> Path:
        path = self.dir / folder
        self.model.save_pretrained(path)
        self.tokenizer.save_pretrained(path)
        return path

    # -------------------------------------------------- 한 단계
    def train_stage(self) -> None:
        import torch
        from transformers import get_linear_schedule_with_warmup

        cfg, stage = self.cfg, self.plan[self.stage_index]
        is_stage1 = stage["name"] == "stage1"
        enc = self.data[f"{stage['name']}_train"]
        total = stage["total_steps"]
        opt = torch.optim.AdamW(self.model.parameters(), lr=self.lr, weight_decay=cfg["weight_decay"])
        sched = get_linear_schedule_with_warmup(opt, int(total * cfg["warmup"]), total)
        scaler = torch.amp.GradScaler(self.device.type, enabled=self.amp)
        optim = {"optimizer": opt, "scheduler": sched, "scaler": scaler}
        if self.pending_optim is not None:
            for key, obj in optim.items():
                obj.load_state_dict(self.pending_optim[key])
            self.pending_optim = None
        bucket = cfg["bucket_batches"] if is_stage1 else 0  # 2단계는 측정(bench) 때와 같게 그냥 섞는다

        while self.stage_step < total:
            epoch, offset = locate(self.stage_step, stage["steps_per_epoch"])
            batches = make_batches(
                enc["lengths"], cfg["batch"], epoch_seed(cfg["seed"], self.stage_index, epoch), bucket
            )
            for rows in batches[offset:]:
                batch, labels = collate(enc, rows, self.device)
                with torch.autocast(self.device.type, dtype=torch.float16, enabled=self.amp):
                    loss = self.model(**batch, labels=labels).loss
                opt.zero_grad(set_to_none=True)
                scaler.scale(loss).backward()
                scaler.unscale_(opt)
                torch.nn.utils.clip_grad_norm_(self.model.parameters(), cfg["clip"])
                scaler.step(opt)
                scaler.update()
                sched.step()
                self.stage_step += 1
                self.session_steps += 1
                value = loss.item()
                if not math.isfinite(value):
                    raise FloatingPointError(f"손실이 {value}입니다 ({stage['name']} {self.stage_step}스텝)")
                self.recent = (self.recent + [value])[-50:]
                if self.first_loss is None and len(self.recent) == 50:
                    self.first_loss = self.mean_loss()  # 처음 50스텝의 평균

                step, last = self.stage_step, self.stage_step >= total
                if step % cfg["log_every"] == 0 or last:
                    self.report(stage, sched.get_last_lr()[0], to_log=True)
                elif step % 20 == 0:
                    self.report(stage, sched.get_last_lr()[0], to_log=False)
                epoch_end = is_epoch_end(step, stage)
                if not is_stage1 and epoch_end:
                    self.record_eval("epoch_end", stage, EVAL_SETS, epoch=epoch + 1)
                elif is_stage1 and step % cfg["eval_every"] == 0 and not last:
                    self.record_eval("periodic", stage, [PRIMARY_EVAL])
                if not last and (step % cfg["save_every"] == 0 or (not is_stage1 and epoch_end)):
                    self.save_checkpoint(stage, optim, "periodic")
                if self.stop.get("requested") and not last:
                    self.save_checkpoint(stage, optim, "stop")
                    raise StopRequested
                if last:
                    break

        if is_stage1:
            self.record_eval("stage_end", stage, EVAL_SETS)
            self.save_model("stage1")
        # 단계가 끝난 자리. 다음 단계는 새 옵티마이저로 시작하므로 모델만 남긴다
        self.save_checkpoint(stage, None, "stage_end")
        self.log.event("stage_done", stage=stage["name"], evals=summarize_evals(self.evals))

    # -------------------------------------------------- 다음 단계가 읽을 수 있는지
    def verify_reload(self, path: Path) -> dict[str, Any]:
        """저장한 모델을 라벨 4개짜리 새 머리로 다시 읽어 본다(다음 단계가 하는 그대로)."""
        import torch
        from transformers import AutoModelForSequenceClassification, AutoTokenizer

        fresh, info = AutoModelForSequenceClassification.from_pretrained(
            path,
            num_labels=4,
            problem_type="multi_label_classification",
            ignore_mismatched_sizes=True,
            output_loading_info=True,
        )
        tokenizer = AutoTokenizer.from_pretrained(path)
        enc = tokenizer(
            ["내일까지 보내드릴게요", "회의는 3시입니다"],
            ["알겠습니다.", "회의는 3시에 합니다."],
            padding=True,
            return_tensors="pt",
            return_token_type_ids=uses_token_type_ids(fresh.config),
        )
        out = fresh(**enc, labels=torch.tensor([[1.0, 0.0, 1.0, 0.0], [0.0, 0.0, 0.0, 0.0]]))
        pair_ok = probe_pair(tokenizer) == (self.probe_ids, "ok")  # 학습 때와 똑같이 토큰으로 바꾸는지
        trained = {k: v.detach().cpu() for k, v in self.model.state_dict().items()}
        same = fresh_only = 0
        for key, value in fresh.state_dict().items():
            if (
                key in trained
                and trained[key].shape == value.shape
                and torch.equal(trained[key].float(), value.float())
            ):
                same += 1
            else:
                fresh_only += 1
        new_keys = sorted({m[0] if isinstance(m, (tuple, list)) else str(m) for m in info["mismatched_keys"]})
        result = {
            "ok": tuple(out.logits.shape) == (2, 4)
            and bool(torch.isfinite(out.loss))
            and same > 0
            and pair_ok,
            "tokenizer_same_as_trained": pair_ok,
            "logits_shape": list(out.logits.shape),
            "bce_loss": round(float(out.loss.detach()), 4),
            "dtype": str(next(fresh.parameters()).dtype),
            "tensors_same_as_trained": same,
            "tensors_new": fresh_only,
            "reinitialized": new_keys,
            "missing_keys": sorted(info["missing_keys"]),
        }
        if not result["ok"]:
            raise RuntimeError(f"저장한 모델을 새 머리로 다시 읽지 못했습니다: {result}")
        return result

    # -------------------------------------------------- 전체
    def run(self) -> dict[str, Any]:
        import torch
        import transformers

        self.setup()
        while self.stage_index < len(self.plan):
            if self.stage_step < self.plan[self.stage_index]["total_steps"]:
                self.train_stage()
            self.stage_index += 1
            self.stage_step = 0
        self.stage_index = len(self.plan) - 1
        self.stage_step = self.plan[-1]["total_steps"]

        model_path = self.save_model("model")
        reload_check = self.verify_reload(model_path)
        result = {
            "status": "done",
            "model": self.spec,
            "run_name": self.cfg["run_name"],
            "summary": summarize_evals(self.evals),
            "evals": self.evals,
            "first_loss": self.first_loss,
            "last_loss": self.mean_loss(),
            "minutes": round(self.elapsed() / 60, 2),
            "train_steps_per_s": self.train_speed(),  # 평가·저장 시간 제외, 이번 실행분
            "peak_gb": self.peak_gb(),
            "peak_reserved_gb": round(torch.cuda.max_memory_reserved() / 2**30, 3)
            if self.device.type == "cuda"
            else 0.0,
            "checkpoint_save_seconds": [round(s, 1) for s in self.save_seconds],
            "hyperparameters": {
                **{k: self.cfg[k] for k in DEFAULTS if k not in ("models", "git_commit")},
                "lr": self.lr,
            },
            "optimizer": "AdamW, 단계마다 새로 만들고 워밍업 뒤 선형으로 줄임",
            "plan": self.plan,
            "token_type_ids": self.use_types,
            "tokenizer_fixed": self.tokenizer_fixed,
            "labels": list(LABELS),
            "data": data_provenance({r: len(d["lengths"]) for r, d in self.data.items()}),
            "model_dir": str(model_path.relative_to(ML_ROOT)).replace("\\", "/"),
            "stage1_dir": f"{self.dir.relative_to(ML_ROOT).as_posix()}/stage1"
            if self.cfg["stage1"]
            else None,
            "reload_check": reload_check,
            "base_model_revision": self.revision,
            "git_commit": read_git_commit(self.cfg["git_commit"]),
            "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            "versions": {
                "torch": torch.__version__,
                "transformers": transformers.__version__,
                "python": sys.version.split()[0],
                "gpu": torch.cuda.get_device_name(0) if self.device.type == "cuda" else None,
            },
            "finished": utc_now(),
        }
        write_json_atomic(self.dir / "result.json", result)
        if not self.cfg["keep_checkpoint"]:
            shutil.rmtree(self.ckpt_path.parent, ignore_errors=True)
        self.log.update(status="done", eta=0.0, summary=result["summary"])
        self.log.event(
            "done", summary=result["summary"], minutes=result["minutes"], peak_gb=result["peak_gb"]
        )
        return result

    def release(self) -> None:
        import torch

        self.model = None
        self.data = {}
        if torch.cuda.is_available():
            torch.cuda.empty_cache()


# ---------------------------------------------------------------- 여러 모델
def preflight(cfg: dict[str, Any], run_dir: Path) -> list[str]:
    """돌릴 모델을 정한다. 이미 끝난 모델은 --resume이면 건너뛰고, 아니면 덮어쓰기 전에 멈춘다."""
    todo = []
    for spec in cfg["models"]:
        folder = run_dir / model_slug(spec)
        done = (folder / "result.json").exists() and _status(folder / "result.json") == "done"
        has_any = folder.exists() and any(folder.iterdir())
        if cfg["overwrite"] and has_any:
            shutil.rmtree(folder)
        elif done and cfg["resume"]:
            print(f"[{spec}] 이미 끝났습니다. 건너뜁니다.", flush=True)
            continue
        elif has_any and not cfg["resume"]:
            raise SystemExit(
                f"{folder}에 예전 결과가 있습니다. --resume(이어서) 또는 --overwrite(지우고 새로)를 붙이세요"
            )
        todo.append(spec)
    return todo


def _status(path: Path) -> str | None:
    try:
        return json.loads(path.read_text(encoding="utf-8")).get("status")
    except (OSError, ValueError):
        return None


def update_summary(run_dir: Path, cfg: dict[str, Any]) -> dict[str, Any]:
    """run 폴더의 모델별 result.json을 모아 summary.json을 다시 쓴다."""
    models: dict[str, Any] = {}
    for spec in cfg["models"]:
        path = run_dir / model_slug(spec) / "result.json"
        try:
            r = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            models[spec] = {"status": "todo"}
            continue
        keep = ("status", "summary", "minutes", "peak_gb", "error", "first_loss", "last_loss")
        models[spec] = {k: r[k] for k in keep if k in r}
    summary = {
        "run_name": cfg["run_name"],
        "stage1": cfg["stage1"],
        "stage2": cfg["stage2"],
        "models": models,
    }
    summary["updated_iso"] = utc_now()
    write_json_atomic(run_dir / "summary.json", summary)
    return summary


def main(argv: Sequence[str] | None = None) -> int:
    cfg = build_config(sys.argv[1:] if argv is None else argv)
    run_dir = artifact_dir("runs", cfg["run_name"])
    todo = preflight(cfg, run_dir)
    update_summary(run_dir, cfg)
    if not todo:
        print("돌릴 모델이 없습니다.")
        return 0

    from transformers import logging as hf_logging

    hf_logging.set_verbosity_error()
    hf_logging.disable_progress_bar()
    cap = cap_gpu_memory()  # Windows 공유 메모리로 넘치지 않게. 모델을 올리기 전에 한 번
    print(f"GPU 메모리 상한 {cap:.1f}GB · run {cfg['run_name']} · 모델 {todo}", flush=True)

    stop: dict[str, Any] = {"requested": False}

    def on_signal(signum: int, _frame: Any) -> None:
        if stop["requested"]:  # 두 번째 신호는 바로 끝낸다
            raise KeyboardInterrupt
        stop["requested"] = True
        print(
            f"멈춤 신호({signum})를 받았습니다. 이번 스텝이 끝나면 체크포인트를 남기고 멈춥니다.", flush=True
        )

    signal.signal(signal.SIGINT, on_signal)
    signal.signal(signal.SIGTERM, on_signal)

    t0 = time.time()
    roles = [r for r, on in (("stage1_train", cfg["stage1"]), ("stage2_train", cfg["stage2"])) if on]
    limits = {"stage1_train": cfg["limit"], "stage2_train": cfg["stage2_limit"]}
    raw = {r: read_pairs(r, limits.get(r, cfg["eval_limit"]), cfg["seed"]) for r in [*roles, *EVAL_SETS]}
    rows = {r: len(d["label"]) for r, d in raw.items()}
    print(f"데이터 읽음 {time.time() - t0:.1f}초 · {rows}", flush=True)

    failed = 0
    for spec in todo:
        trainer = Trainer(cfg, spec, run_dir, raw, stop)
        try:
            trainer.run()
        except StopRequested:
            trainer.log.update(status="interrupted")
            trainer.log.event("interrupted", stage_step=trainer.stage_step)
            update_summary(run_dir, cfg)
            return 130
        except Exception as exc:  # 한 모델이 실패해도 기록을 남기고 다음으로 간다
            traceback.print_exc()
            failed += 1
            error = f"{type(exc).__name__}: {exc}"[:500]
            trainer.log.update(status="failed", error=error)
            trainer.log.event("failed", error=error, trace=traceback.format_exc()[-2000:])
            write_json_atomic(
                trainer.dir / "result.json",
                {
                    "status": "failed",
                    "model": spec,
                    "run_name": cfg["run_name"],
                    "error": error,
                    "evals": trainer.evals,
                },
            )
        finally:
            trainer.release()
            update_summary(run_dir, cfg)
    summary = update_summary(run_dir, cfg)
    print(json.dumps(summary, ensure_ascii=False, indent=1), flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
