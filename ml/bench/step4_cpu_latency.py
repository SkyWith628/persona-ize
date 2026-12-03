"""4단계: CPU에서 문장 쌍 하나를 판정하는 데 걸리는 시간을 잰다.

실행: docker compose -f ml/docker-compose.yml run --rm train python bench/step4_cpu_latency.py

- 운영 서버에는 GPU가 없다. 학습은 GPU로 하지만 판정은 CPU로 한다.
- 판정은 순전파만 한다(답만 내고 고치지 않는다). 학습보다 훨씬 가볍다.
- CPU 스레드 수를 바꿔 가며 잰다. 운영 서버가 이 PC(16스레드)보다 작을 것이기 때문이다.
"""

from __future__ import annotations

import statistics
import sys
import time

import torch
from transformers import AutoModelForSequenceClassification, logging

logging.set_verbosity_error()

MODELS = sys.argv[1:] or ["klue/roberta-base", "beomi/KcELECTRA-base-v2022"]
SEQ_LENS = [32, 64, 256]  # 32 = 짧은 메시지 쌍, 64 = 보통, 256 = 상한
THREADS = [1, 2, 4]
WARMUP, RUNS = 5, 30

print(f"{'모델':28s} {'스레드':>5s} {'길이':>4s} {'중앙값':>8s} {'느린 5%':>8s}")
for name in MODELS:
    model = AutoModelForSequenceClassification.from_pretrained(
        name, num_labels=4, problem_type="multi_label_classification"
    )
    model.float().eval()  # 반정밀도로 저장된 모델도 CPU에서는 일반 정밀도로 잰다
    vocab = model.config.vocab_size
    for threads in THREADS:
        torch.set_num_threads(threads)
        for seq_len in SEQ_LENS:
            ids = torch.randint(5, vocab, (1, seq_len))
            mask = torch.ones_like(ids)
            times = []
            with torch.inference_mode():
                for i in range(WARMUP + RUNS):
                    start = time.perf_counter()
                    model(input_ids=ids, attention_mask=mask)
                    if i >= WARMUP:
                        times.append((time.perf_counter() - start) * 1000)
            times.sort()
            p95 = times[int(len(times) * 0.95) - 1]
            print(f"{name:28s} {threads:5d} {seq_len:4d} {statistics.median(times):6.0f}ms {p95:6.0f}ms")
    size_mb = sum(p.numel() * p.element_size() for p in model.parameters()) / 2**20
    print(f"  → 메모리에 올린 크기: {size_mb:.0f} MB")
    del model
