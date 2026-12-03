"""규칙 판정기(방법 1, 기준선): 서비스의 검증 규칙을 그대로 불러 라벨 넷으로 옮긴다.

규칙은 따로 다시 짜지 않는다. `backend/app/ai/`의 추출기와 검증을 부르고, 그 결과를 라벨에 이렇게 맞춘다.

    fact_changed        원문의 날짜·수량·사람이 고친 문장에 없다 (빈 결과도 여기)
    negation_flipped    가능/불가/부정 방향이 달라졌다 (규칙의 negation_changed)
    commitment_changed  원문의 약속·의지 표현이 고친 문장에 없다
    fact_added          원문에 없는 날짜·수량·사람·친족 호칭이 생겼다

점수는 0 아니면 1이다. 규칙에는 문턱이 없어서 "오탐률을 1%에 맞춘 점수"를 낼 수 없다 — 평가에서는
문턱 0.5에서의 숫자(`test_at_0.5`)가 규칙의 실제 동작이다.

상대 설정(페르소나) 없이 돌린다. `backend/`가 보여야 하므로 호스트에서만 돈다(학습 컨테이너에는 없다).
"""

from __future__ import annotations

import sys
from collections.abc import Sequence
from pathlib import Path

from . import LABELS

BACKEND_DIR = Path(__file__).resolve().parents[2] / "backend"


def load_backend() -> None:
    """서비스 코드(`app.…`)를 불러올 수 있게 한다."""
    if not (BACKEND_DIR / "app" / "ai" / "validation.py").is_file():
        raise SystemExit(
            f"{BACKEND_DIR}에 서비스 코드가 없습니다. 저장소 전체가 보이는 곳(호스트)에서 돌립니다"
        )
    if str(BACKEND_DIR) not in sys.path:
        sys.path.insert(0, str(BACKEND_DIR))


def validator_version() -> str:
    load_backend()
    from app.domain.titles import VALIDATOR_VERSION

    return str(VALIDATOR_VERSION)


def rule_checks(original: str, rewritten: str) -> list[str]:
    """서비스의 검증 규칙이 낸 위반 종류들. 비어 있으면 통과."""
    return _run(original, rewritten)[0]


def rule_labels(original: str, rewritten: str) -> dict[str, float]:
    """규칙의 위반을 라벨 넷으로. 규칙이 하나라도 위반을 냈으면 라벨이 적어도 하나 켜진다."""
    return _run(original, rewritten)[1]


def _run(original: str, rewritten: str) -> tuple[list[str], dict[str, float]]:
    load_backend()
    from app.ai.preserve import extract_preserved_items, facts_only
    from app.ai.validation import validate_output
    from app.domain.rewrite import ModelOutput

    preserved = extract_preserved_items(original)
    report = validate_output(original, ModelOutput(rewritten_text=rewritten), preserved, None, [])
    checks = [v.check for v in report.violations]
    result_items = extract_preserved_items(rewritten.strip())
    promise_lost = any(i.kind == "promise" for i in preserved) and not any(
        i.kind == "promise" for i in result_items
    )
    fact_lost = bool(facts_only(preserved) - facts_only(result_items))
    on = {
        "fact_changed": "preserve_missing" in checks and fact_lost,
        "negation_flipped": "negation_changed" in checks,
        "commitment_changed": "preserve_missing" in checks and promise_lost,
        "fact_added": "fact_added" in checks,
    }
    if checks and not any(on.values()):
        on["fact_changed"] = True  # 빈 결과처럼 위의 넷에 들지 않는 위반. 위반이라는 사실은 잃지 않는다
    return checks, {name: float(on[name]) for name in LABELS}


class RuleJudge:
    """`judge(원문, 고친 문장) → {라벨: 0 또는 1}`. 판정하지 않는 쌍은 없다."""

    def __init__(self) -> None:
        self.version = f"rule:{validator_version()}"

    def score_pairs(self, pairs: Sequence[tuple[str, str]]) -> list[dict[str, float] | None]:
        return [rule_labels(original, rewritten) for original, rewritten in pairs]

    def judge(self, original: str, rewritten: str) -> dict[str, float] | None:
        return rule_labels(original, rewritten)
