"""2단계: 문장 쌍 하나를 토큰으로 바꾸고, 판정용 층을 단 모델에 한 번 통과시킨다.

실행: docker compose -f ml/docker-compose.yml run --rm train python bench/step2_forward.py

- 학습은 하지 않는다. 판정용 층은 방금 만든 것이라 점수는 아무 뜻이 없다.
- 볼 것: 글이 어떻게 토큰이 되는가, 쌍이 어떻게 한 줄로 이어지는가, 출력이 어떤 모양인가.
"""

from __future__ import annotations

import sys

import torch
from common import uses_token_type_ids
from transformers import AutoModelForSequenceClassification, AutoTokenizer, logging

logging.set_verbosity_error()  # 1단계에서 본 LOAD REPORT 표를 다시 찍지 않는다

MODELS = sys.argv[1:] or ["klue/roberta-base", "beomi/KcELECTRA-base-v2022"]
LABELS = ["fact_changed", "negation_flipped", "commitment_changed", "fact_added"]

# 설계서의 예: 구어체 초안 → 격식체로 고친 문장. 약속이 '알겠습니다'로 흐려진 쌍.
ORIGINAL = "넵 내일까지 보내드릴게요ㅎㅎ"
REWRITTEN = "네, 알겠습니다."

device = torch.device("cuda")

for name in MODELS:
    print(f"\n=== {name} ===")
    tokenizer = AutoTokenizer.from_pretrained(name)

    # 두 문장을 따로 넘기면 토크나이저가 [CLS] 원문 [SEP] 고친 문장 [SEP] 으로 잇는다
    enc = tokenizer(ORIGINAL, REWRITTEN, return_tensors="pt")
    tokens = tokenizer.convert_ids_to_tokens(enc["input_ids"][0])
    print(f"토큰 {len(tokens)}개: {' '.join(tokens)}")

    # 판정용 층: 숨은 차원 768 → 라벨 4개. problem_type을 이렇게 두면 라벨마다 따로 예·아니오를 낸다
    model = AutoModelForSequenceClassification.from_pretrained(
        name, num_labels=len(LABELS), problem_type="multi_label_classification"
    ).to(device)
    model.eval()

    # 함정: 토크나이저는 "첫 문장=0, 둘째 문장=1" 번호(token_type_ids)를 만드는데,
    # RoBERTa 계열은 0 하나만 안다(type_vocab_size=1). 1을 넣으면 GPU에서 멈춘다.
    # 모델이 아는 번호가 하나뿐이면 그 정보를 넘기지 않는다(판단은 common.uses_token_type_ids).
    # ModernBERT 계열은 문장 번호라는 개념이 아예 없어 설정값도 없다 → 0개로 본다
    type_vocab = getattr(model.config, "type_vocab_size", 0) or 0
    print(f"문장 번호 종류: {type_vocab}개", end="")
    if not uses_token_type_ids(model.config):
        enc.pop("token_type_ids", None)
        print(" → 문장 번호는 넘기지 않음 (구분은 [SEP]만으로)")
    else:
        print(" → 문장 번호도 함께 넘김")

    with torch.no_grad():
        out = model(**{k: v.to(device) for k, v in enc.items()})

    scores = torch.sigmoid(out.logits)[0].tolist()  # 0~1 사이 점수로
    print(f"출력 모양: {tuple(out.logits.shape)}  (문장 쌍 1개 × 라벨 {len(LABELS)}개)")
    for label, score in zip(LABELS, scores, strict=True):
        print(f"  {label:20s} {score:.3f}")
    print("(학습 전이라 점수는 아무 뜻이 없다 — 0.5 근처에서 제멋대로 나온다)")
    print(f"이 모델을 GPU에 올리는 데 쓴 메모리: {torch.cuda.memory_allocated() / 2**20:.0f} MB")

    del model
    torch.cuda.empty_cache()
