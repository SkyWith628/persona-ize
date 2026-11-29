"""임베딩 판정기(방법 2): 서비스가 쓰는 임베딩 위에 작은 분류기만 얹는다. 가장 싸게 얻는 수준을 본다.

    임베딩   `intfloat/multilingual-e5-small`. 원문과 고친 문장을 따로 넣는다. e5는 대칭 과제(두 문장의
             뜻 견주기)에 양쪽 모두 `query: ` 접두를 붙이라고 한다.
    특징     [u, v, |u − v|, u × v] (384 × 4 = 1,536). 학습 묶음의 평균·표준편차로 맞춘다.
    분류기   선형 한 층(라벨 4개). 가중치 감쇠는 검증 묶음의 손실이 가장 낮은 값을 고른다.

학습은 `train_embedding.py`, 읽어서 판정하는 것은 `EmbeddingJudge`. torch·sentence-transformers는 쓸 때에야
불러온다(호스트에서는 `with_prefix`·`choose_l2`만 쓸 수 있다).
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from . import LABELS

ENCODER = "intfloat/multilingual-e5-small"
PREFIX = "query: "
CLASSIFIER_FILE = "classifier.pt"


def with_prefix(texts: Sequence[str]) -> list[str]:
    return [PREFIX + text for text in texts]


def choose_l2(val_losses: Mapping[float, float]) -> float:
    """검증 손실이 가장 낮은 가중치 감쇠. 같으면 더 센 쪽(덜 외운 쪽)."""
    if not val_losses:
        raise ValueError("견줄 값이 없습니다")
    return min(val_losses, key=lambda l2: (val_losses[l2], -l2))


def load_encoder(name: str = ENCODER, device: str | None = None) -> Any:
    from sentence_transformers import SentenceTransformer

    return SentenceTransformer(name, device=device)


def embed(encoder: Any, texts: Sequence[str], batch: int = 64) -> Any:
    """문장마다 길이 1로 맞춘 벡터 (torch 텐서, CPU). 같은 문장은 한 번만 넣는다."""
    import torch

    unique = list(dict.fromkeys(texts))
    vectors = encoder.encode(
        with_prefix(unique), batch_size=batch, normalize_embeddings=True, convert_to_tensor=True
    )
    index = {text: i for i, text in enumerate(unique)}
    return vectors.float().cpu()[torch.tensor([index[t] for t in texts])]


def pair_features(u: Any, v: Any) -> Any:
    import torch

    return torch.cat([u, v, (u - v).abs(), u * v], dim=-1)


class EmbeddingJudge:
    """`judge(원문, 고친 문장) → {라벨: 점수}`.

    e5는 글을 512토큰에서 자른다. 메시지 길이에서는 닿지 않아 "판정하지 않음"은 내지 않는다.
    """

    def __init__(self, model_dir: Path, *, device: str | None = None, batch: int = 64) -> None:
        import torch

        self.dir = Path(model_dir)
        info = json.loads((self.dir / "judge.json").read_text(encoding="utf-8"))
        if tuple(info["labels"]) != LABELS:
            raise ValueError(f"모델의 라벨 순서가 다릅니다: {info['labels']}")
        self.version = str(info["version"])
        self.batch = batch
        self.encoder = load_encoder(info["encoder"], device)
        state = torch.load(self.dir / CLASSIFIER_FILE, map_location="cpu", weights_only=True)
        self.weight, self.bias = state["weight"], state["bias"]
        self.mean, self.std = state["mean"], state["std"]

    def score_pairs(self, pairs: Sequence[tuple[str, str]]) -> list[dict[str, float] | None]:
        import torch

        if not pairs:
            return []
        u = embed(self.encoder, [o for o, _ in pairs], self.batch)
        v = embed(self.encoder, [r for _, r in pairs], self.batch)
        x = (pair_features(u, v) - self.mean) / self.std
        scores = torch.sigmoid(x @ self.weight.T + self.bias).tolist()
        return [dict(zip(LABELS, row, strict=True)) for row in scores]

    def judge(self, original: str, rewritten: str) -> dict[str, float] | None:
        return self.score_pairs([(original, rewritten)])[0]
