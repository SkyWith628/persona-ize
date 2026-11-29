"""의미 보존 판정기들. 규칙·임베딩·미세조정 모델·Claude를 같은 모양으로 감싼다.

모양은 하나다: `judge(원문, 고친 문장) → {라벨: 0~1 점수}`. 판정하지 않은 쌍은 None.
지금 있는 것은 미세조정 모델(`finetuned.py`)뿐이다.
"""

from __future__ import annotations

from typing import Protocol

# 라벨 순서. 학습한 모델의 출력 번호도 이 순서다. 바꾸면 저장된 모델과 어긋난다.
LABELS = ("fact_changed", "negation_flipped", "commitment_changed", "fact_added")


class Judge(Protocol):
    """판정기가 지켜야 하는 모양."""

    version: str  # 실행 기록에 남기는 이름 (예: judge:skt__A.X-Encoder-base:datagen-v1:seed42)

    def judge(self, original: str, rewritten: str) -> dict[str, float] | None: ...
