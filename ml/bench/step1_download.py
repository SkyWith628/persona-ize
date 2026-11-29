"""1단계: 기반 모델 두 개를 내려받고, 무엇을 받았는지 본다.

실행: docker compose -f ml/docker-compose.yml run --rm train python bench/step1_download.py

- 받은 파일은 hf-cache 볼륨(/cache/huggingface)에 남는다. 다음 실행부터는 다시 받지 않는다.
- 여기서는 GPU를 쓰지 않는다. 파일을 받고 크기를 세기만 한다.
"""

from __future__ import annotations

import os
import sys

from huggingface_hub import snapshot_download
from transformers import AutoConfig, AutoModel, AutoTokenizer

# 뒤에 모델 이름을 적으면 그 모델만 본다: python bench/step1_download.py klue/roberta-large
MODELS = sys.argv[1:] or ["klue/roberta-base", "beomi/KcELECTRA-base-v2022"]

# 학습에 필요한 파일만 받는다 (TensorFlow·Flax용 가중치는 받지 않는다)
WANTED = ["*.json", "*.txt", "*.safetensors", "pytorch_model.bin"]


def folder_size_mb(path: str) -> float:
    total = 0
    for root, _, files in os.walk(path):
        for name in files:
            total += os.path.getsize(os.path.join(root, name))
    return total / 2**20


for name in MODELS:
    print(f"\n=== {name} ===")
    path = snapshot_download(name, allow_patterns=WANTED)
    files = sorted(os.listdir(path))
    # safetensors가 있으면 같은 가중치의 옛 형식(pytorch_model.bin)은 쓰지 않는다
    print(f"받은 파일: {', '.join(files)}")
    print(f"폴더 크기: {folder_size_mb(path):.0f} MB")

    config = AutoConfig.from_pretrained(name)
    tokenizer = AutoTokenizer.from_pretrained(name)
    model = AutoModel.from_pretrained(name)
    params = sum(p.numel() for p in model.parameters())

    print(f"모델 종류: {config.model_type}")
    print(
        f"층 수: {config.num_hidden_layers} / 숨은 차원: {config.hidden_size} / "
        f"어텐션 머리: {config.num_attention_heads}"
    )
    print(f"파라미터: {params / 1e6:.1f}백만 개")
    print(f"낱말 조각 사전 크기: {tokenizer.vocab_size:,}")
    print(f"한 번에 넣을 수 있는 최대 길이: {config.max_position_embeddings} 토큰")
    print(f"특수 토큰: 시작={tokenizer.cls_token} 구분={tokenizer.sep_token} 채움={tokenizer.pad_token}")
