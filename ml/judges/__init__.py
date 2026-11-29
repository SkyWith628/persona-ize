"""의미 보존 판정기들. 규칙·임베딩·미세조정 모델·Claude를 같은 모양으로 감싼다.

모양은 하나다: `judge(원문, 고친 문장) → {라벨: 0~1 점수}`. 판정하지 않은 쌍은 None.
지금 있는 것: 규칙(`rule.py`, 방법 1) · 임베딩 + 선형 분류기(`embedding.py`, 방법 2) · 미세조정 모델
(`finetuned.py`). 저장된 모델 폴더는 `load_judge`가 종류를 보고 읽는다.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Protocol

# 라벨 순서. 학습한 모델의 출력 번호도 이 순서다. 바꾸면 저장된 모델과 어긋난다.
LABELS = ("fact_changed", "negation_flipped", "commitment_changed", "fact_added")


class Judge(Protocol):
    """판정기가 지켜야 하는 모양."""

    version: str  # 실행 기록에 남기는 이름 (예: judge:skt__A.X-Encoder-base:datagen-v1:seed42)

    def judge(self, original: str, rewritten: str) -> dict[str, float] | None: ...

    def score_pairs(self, pairs: Sequence[tuple[str, str]]) -> list[dict[str, float] | None]:
        """쌍마다 점수. 순서는 받은 그대로."""
        ...


def judge_kind(model_dir: Path) -> str:
    """모델 폴더의 `judge.json`에 적힌 종류. 적혀 있지 않으면 미세조정 모델이다."""
    try:
        info = json.loads((Path(model_dir) / "judge.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "finetuned"
    return str(info.get("kind", "finetuned"))


def load_judge(model_dir: Path, *, batch: int = 64) -> Judge:
    """저장된 모델 폴더를 그 종류의 판정기로 읽는다."""
    kind = judge_kind(model_dir)
    if kind == "embedding":
        from .embedding import EmbeddingJudge

        return EmbeddingJudge(model_dir, batch=batch)
    if kind == "finetuned":
        from .finetuned import FinetunedJudge

        return FinetunedJudge(model_dir, batch=batch)
    raise ValueError(f"모르는 판정기 종류: {kind}")
