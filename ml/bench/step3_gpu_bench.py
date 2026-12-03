"""3단계: 학습할 때 GPU 메모리를 얼마나 쓰고 얼마나 빠른지 잰다.

실행: docker compose -f ml/docker-compose.yml run --rm train python bench/step3_gpu_bench.py

- 데이터는 가짜다(아무 토큰 번호). 메모리와 속도는 입력의 **모양**(배치 크기 × 길이)으로 정해지고
  내용과는 무관하므로, 가짜 입력으로 재도 실제 학습과 같은 값이 나온다.
- 학습 한 스텝 = 순전파(답 내기) → 손실(틀린 정도) → 역전파(어디를 고칠지) → 가중치 고치기.
  이 네 가지를 실제와 똑같이 한다.
- 재는 조합: 모델 2 × 길이 2(64, 256) × 배치 3(16, 32, 64) × 정밀도 2(혼합, 일반).
"""

from __future__ import annotations

import sys
import time

import torch
from common import cap_gpu_memory
from transformers import AutoModelForSequenceClassification, logging

logging.set_verbosity_error()

MODELS = sys.argv[1:] or ["klue/roberta-base", "beomi/KcELECTRA-base-v2022"]
SEQ_LENS = [64, 256]  # 64 = 보통 메시지 쌍, 256 = 설계서의 상한(가장 나쁜 경우)
BATCHES = [16, 32, 64]
WARMUP, STEPS = 5, 30  # 처음 몇 스텝은 준비 작업이 섞여 느리므로 빼고 잰다
PLAN_PAIRS, PLAN_EPOCHS = 10_000, 5  # 설계서의 가장 큰 학습: 1만 쌍 × 5에폭

device = torch.device("cuda")

# Windows에서는 GPU 전용 메모리가 다 차면 오류 대신 일반 메모리(공유 메모리)로 넘겨 쓴다.
# 그러면 멈추지는 않지만 수십 배 느려져서 잰 값이 쓸모없다.
# 지금 비어 있는 양보다 조금 적게 상한을 걸어, 넘치면 바로 "메모리 부족"으로 끝나게 한다.
print(f"이 실행의 메모리 상한: {cap_gpu_memory():.1f}GB")

print(
    f"GPU: {torch.cuda.get_device_name(0)} / 전체 {torch.cuda.mem_get_info()[1] / 2**30:.1f}GB / "
    f"지금 여유 {torch.cuda.mem_get_info()[0] / 2**30:.1f}GB"
)
print(
    f"{'모델':28s} {'길이':>4s} {'배치':>4s} {'정밀도':>6s} {'최대 메모리':>10s} "
    f"{'스텝/초':>8s} {'쌍/초':>7s} {'1만쌍×5에폭':>12s}"
)


def bench(name: str, seq_len: int, batch: int, amp: bool) -> None:
    torch.cuda.empty_cache()
    torch.cuda.reset_peak_memory_stats()
    model = (
        AutoModelForSequenceClassification.from_pretrained(
            name, num_labels=4, problem_type="multi_label_classification"
        )
        .float()
        .to(device)
    )  # 가중치가 반정밀도로 저장된 모델(A.X)도 같은 조건으로 잰다
    model.train()
    opt = torch.optim.AdamW(model.parameters(), lr=2e-5, weight_decay=0.01)
    scaler = torch.amp.GradScaler("cuda", enabled=amp)
    vocab = model.config.vocab_size
    ids = torch.randint(5, vocab, (batch, seq_len), device=device)
    mask = torch.ones_like(ids)
    labels = torch.randint(0, 2, (batch, 4), device=device).float()

    try:
        for step in range(WARMUP + STEPS):
            if step == WARMUP:
                torch.cuda.synchronize()
                start = time.perf_counter()
            with torch.autocast("cuda", dtype=torch.float16, enabled=amp):
                loss = model(input_ids=ids, attention_mask=mask, labels=labels).loss
            opt.zero_grad(set_to_none=True)
            scaler.scale(loss).backward()
            scaler.step(opt)
            scaler.update()
        torch.cuda.synchronize()
        per_step = (time.perf_counter() - start) / STEPS
        peak = torch.cuda.max_memory_allocated() / 2**30
        total_steps = PLAN_PAIRS * PLAN_EPOCHS / batch
        minutes = total_steps * per_step / 60
        print(
            f"{name:28s} {seq_len:4d} {batch:4d} {'혼합' if amp else '일반':>6s} {peak:8.2f}GB "
            f"{1 / per_step:8.1f} {batch / per_step:7.0f} {minutes:10.1f}분"
        )
    except torch.OutOfMemoryError:
        print(f"{name:28s} {seq_len:4d} {batch:4d} {'혼합' if amp else '일반':>6s}   메모리 부족")
    finally:
        del model, opt
        torch.cuda.empty_cache()


for name in MODELS:
    for seq_len in SEQ_LENS:
        for batch in BATCHES:
            for amp in (True, False):
                bench(name, seq_len, batch, amp)
