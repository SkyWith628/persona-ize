"""반말 호칭 + 존댓말 어미 섞임 점검 (`casual_vocative_with_polite`, `address_register_check`).

블라인드 평가(12-07)에서 가장 낮은 점수를 받은 꼴 — "서연아, … 드릴게요". 모델은 부르지 않는다.
문장은 전부 지어낸 것이다.
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import pytest

from app.ai.prompt import PROMPTS_DIR
from app.ai.providers.fake import ScriptedProvider
from app.ai.retrieval.base import NullRetriever
from app.ai.validation import casual_vocative_with_polite
from app.ai.workflow import RewriteWorkflow
from app.core.errors import ModelUnavailableError
from app.domain.contact import Contact
from app.domain.persona import PersonaSettings
from app.domain.rewrite import ModelOutput, RewriteInput

DRAFT = "서연아 API 문서 오늘 오전까진 힘들 것 같아 오후 4시까지 줄게 미안"
MIXED = ModelOutput(
    rewritten_text="서연아, API 문서 오늘 오전까진 힘들 것 같아요. 오후 4시까지 드릴게요 미안해요"
)
POLITE = ModelOutput(rewritten_text="API 문서 오늘 오전까진 힘들 것 같아요. 오후 4시까지 드릴게요. 미안해요")
CASUAL = ModelOutput(rewritten_text="서연아, API 문서 오늘 오전까진 힘들 것 같아. 오후 4시까지 줄게. 미안!")
BAD_FACTS = ModelOutput(rewritten_text="API 문서 오늘 오후 5시까지 드릴게요.")


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.mark.parametrize(
    ("text", "alias", "expected"),
    [
        ("서연아 내일 점심은 안 되고, 금요일 점심 어때요? 국밥 또 ㄱ?", "이서연", "서연아"),
        ("서연아 미안, 오늘 점심은 같이 못 먹어요. 1시에 보고 들어가야 돼서요.", "서연", "서연아"),
        ("서연아, 금요일 반차 승인 부탁드립니다.", "이서연", "서연아"),
        ("서연아 내일 점심은 안 될 것 같아ㅠ 대신 금요일 점심 어때?", "이서연", None),  # 반말끼리
        ("내일 점심은 안 될 것 같아요. 금요일 어때요?", "이서연", None),  # 호칭 없음
        ("서연 파트장님, 이번 주 일요일에 이사하는데요.", "이서연", None),  # 존댓말 호칭
        ("괜찮아, 금요일에 봬요.", "이서연", None),  # 이름이 아닌 '-아'
        ("서연아, 금요일에 봬요.", "", None),  # 별칭이 없으면 보지 않는다
        ("서연아, 금요일에 봬요.", "서연 파트장님", None),  # 직함이 섞인 별칭도
        ("유진아 어제 못 가서 미안해요", "김유진", "유진아"),
    ],
)
def test_casual_vocative_with_polite(text: str, alias: str, expected: str | None) -> None:
    assert casual_vocative_with_polite(text, alias) == expected


def make(outputs: list[ModelOutput | Exception], **flags: bool) -> tuple[RewriteWorkflow, ScriptedProvider]:
    null = NullRetriever()
    provider = ScriptedProvider(outputs)
    wf = RewriteWorkflow(
        provider=provider,
        retrievers={"A": null, "B": null, "C": null, "D": null},
        prompt_version="rewrite-v6",
        **flags,
    )
    return wf, provider


def _contact() -> Contact:
    return Contact(
        id=uuid4(), user_id="u", alias="이서연", relationship_type="colleague", created_at=datetime.now(UTC)
    )


def _inp(contact: Contact) -> RewriteInput:
    return RewriteInput(
        user_id="u", contact_id=contact.id, draft_text=DRAFT, draft_version=1, situation="일정 지연"
    )


async def _run(outputs: list[ModelOutput | Exception], **flags: bool):  # noqa: ANN202
    wf, provider = make(outputs, **flags)
    contact = _contact()
    r = await wf.run(_inp(contact), contact, PersonaSettings(formality=3))
    return r, provider


@pytest.mark.anyio
async def test_mixed_output_is_rewritten_once() -> None:
    r, provider = await _run([MIXED, POLITE], address_register_check=True)
    assert r.status == "recommended" and r.result_text == POLITE.rewritten_text
    assert r.attempts == 2 and provider.calls == 2 and r.warnings == []
    # 재생성 지시: 호칭과 이전 결과, 업무/사적 기준이 들어간다. 사실 검증 실패용 꼬리말은 아니다
    second = provider.prompts[1]
    assert "'서연아'" in second and MIXED.rewritten_text in second and "사적인 부탁" in second
    assert second.startswith(provider.prompts[0]) and "위반 항목" not in second


@pytest.mark.anyio
async def test_second_still_mixed_is_recommended_with_warning() -> None:
    r, provider = await _run([MIXED, MIXED, POLITE], address_register_check=True)
    assert r.status == "recommended" and r.attempts == 2 and provider.calls == 2
    assert len(r.warnings) == 1 and "서연아" in r.warnings[0] and "첫 결과" not in r.warnings[0]


@pytest.mark.anyio
@pytest.mark.parametrize("second", [BAD_FACTS, ModelUnavailableError("503")])
async def test_unusable_second_recommends_first_with_warning(second: ModelOutput | Exception) -> None:
    r, provider = await _run([MIXED, second], address_register_check=True)
    assert r.status == "recommended" and r.result_text == MIXED.rewritten_text
    assert provider.calls == 2 and len(r.warnings) == 1 and "첫 결과" in r.warnings[0]


@pytest.mark.anyio
async def test_consistent_output_and_check_off_make_no_extra_call() -> None:
    r, provider = await _run([CASUAL, POLITE], address_register_check=True)
    assert r.result_text == CASUAL.rewritten_text and provider.calls == 1 and r.warnings == []
    r, provider = await _run([MIXED, POLITE])  # 꺼져 있으면 예전 그대로
    assert r.result_text == MIXED.rewritten_text and provider.calls == 1 and r.warnings == []


@pytest.mark.anyio
async def test_fact_failure_first_leaves_no_room_for_address_retry() -> None:
    r, provider = await _run([BAD_FACTS, MIXED], address_register_check=True)
    assert r.status == "recommended" and r.result_text == MIXED.rewritten_text and provider.calls == 2
    assert len(r.warnings) == 1 and "서연아" in r.warnings[0]


@pytest.mark.anyio
async def test_register_post_check_takes_the_one_retry_first() -> None:
    """두 점검이 켜져도 다시 쓰는 것은 한 번이다. 반말 출력에 격식 5 → 말투 점검이 먼저 쓴다."""
    wf, provider = make([CASUAL, MIXED, POLITE], address_register_check=True, register_post_check=True)
    contact = _contact()
    r = await wf.run(_inp(contact), contact, PersonaSettings(formality=5))
    assert r.attempts == 2 and provider.calls == 2 and r.result_text == MIXED.rewritten_text
    assert any("서연아" in w for w in r.warnings)


def test_v6_prompt_states_the_rule_and_keeps_v5_intact() -> None:
    v5 = (PROMPTS_DIR / "rewrite-v5" / "system.md").read_text("utf-8")
    v6 = (PROMPTS_DIR / "rewrite-v6" / "system.md").read_text("utf-8")
    assert "호칭과 말투 단계를 맞춘다" in v6 and "호칭과 말투 단계를 맞춘다" not in v5
    for name in ("user.md", "regenerate.md"):
        assert (PROMPTS_DIR / "rewrite-v6" / name).read_text("utf-8") == (
            PROMPTS_DIR / "rewrite-v5" / name
        ).read_text("utf-8")
