"""의미 보존 판정 모델을 워크플로에 붙였을 때의 갈림길. 판정기는 가짜(torch 없음).

꺼짐: 예전과 같다 · warn: 경고만 · enforce: 규칙 위반과 같은 길(재생성 1회 → 원문 유지).
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from uuid import uuid4

import pytest

from app.ai.judge import LABELS, flag_notes, read_judge_info
from app.ai.providers.fake import ScriptedProvider
from app.ai.retrieval.base import NullRetriever
from app.ai.workflow import RewriteWorkflow
from app.core.config import Settings
from app.domain.contact import Contact
from app.domain.persona import PersonaSettings
from app.domain.rewrite import ModelOutput, RewriteInput
from app.domain.titles import VALIDATOR_VERSION

DRAFT = "오늘 정리해서 내일 오전까지 보내드릴게요."
GOOD = ModelOutput(rewritten_text="팀장님, 오늘 정리해서 내일 오전까지 보내드리겠습니다.")
# 규칙은 통과한다(날짜·약속이 그대로). 원문에 없던 사정이 덧붙었다 — 판정 모델이 잡을 몫
ADDED = ModelOutput(
    rewritten_text="팀장님, 일정이 늦어져 죄송합니다. 오늘 정리해서 내일 오전까지 보내드리겠습니다."
)
BROKEN = ModelOutput(rewritten_text="팀장님, 내일 오후까지 보내드리겠습니다.")  # 규칙이 막는다


class FakeJudge:
    """글에 '늦어져'가 있으면 fact_added. 부른 횟수를 센다."""

    version = "judge:fake"

    def __init__(self, *, fail: bool = False) -> None:
        self.calls: list[tuple[str, str]] = []
        self.fail = fail

    def flagged(self, original: str, rewritten: str) -> list[str]:
        self.calls.append((original, rewritten))
        if self.fail:
            raise RuntimeError("모델 파일이 깨졌다")
        return ["fact_added"] if "늦어져" in rewritten else []


def make(outputs, judge=None, mode="off"):
    null = NullRetriever()
    provider = ScriptedProvider(outputs)
    wf = RewriteWorkflow(
        provider=provider,
        retrievers={"A": null, "B": null, "C": null, "D": null},
        prompt_version="rewrite-v1",
        judge=judge,
        judge_mode=mode,
    )
    contact = Contact(
        id=uuid4(), user_id="u", alias="박지현", relationship_type="superior", created_at=datetime.now(UTC)
    )
    inp = RewriteInput(
        user_id="u", contact_id=contact.id, draft_text=DRAFT, draft_version=1, situation="업무 보고"
    )
    return wf, provider, (inp, contact, PersonaSettings(formality=5, address_term="팀장님"))


@pytest.mark.anyio
async def test_off_is_the_old_behaviour_even_with_a_judge_attached() -> None:
    judge = FakeJudge()
    wf, _, args = make([ADDED], judge, "off")
    r = await wf.run(*args)
    assert (r.status, r.attempts, r.warnings) == ("recommended", 1, [])
    assert judge.calls == [] and r.validator_version == VALIDATOR_VERSION


@pytest.mark.anyio
async def test_warn_keeps_the_result_and_adds_one_warning() -> None:
    judge = FakeJudge()
    wf, _, args = make([ADDED], judge, "warn")
    r = await wf.run(*args)
    assert (r.status, r.attempts, r.validation.passed) == ("recommended", 1, True)
    assert r.result_text == ADDED.rewritten_text
    assert len(r.warnings) == 1 and "판정 모델" in r.warnings[0] and "덧붙었을" in r.warnings[0]
    assert judge.calls == [(DRAFT, ADDED.rewritten_text)]
    assert r.validator_version == f"{VALIDATOR_VERSION}+warn:judge:fake"


@pytest.mark.anyio
async def test_warn_says_nothing_about_a_clean_result() -> None:
    wf, _, args = make([GOOD], FakeJudge(), "warn")
    r = await wf.run(*args)
    assert r.status == "recommended" and r.warnings == []


@pytest.mark.anyio
async def test_enforce_regenerates_with_the_judges_note_and_accepts_a_clean_second_try() -> None:
    wf, provider, args = make([ADDED, GOOD], FakeJudge(), "enforce")
    r = await wf.run(*args)
    assert (r.status, r.attempts, r.result_text) == ("recommended", 2, GOOD.rewritten_text)
    assert [(a.attempt, a.passed) for a in r.attempt_log] == [(1, False), (2, True)]
    assert [v.check for v in r.attempt_log[0].violations] == ["meaning_changed"]
    assert "덧붙었을" in provider.prompts[1]  # 재생성 프롬프트에 무엇이 문제였는지 들어간다
    assert r.warnings == []


@pytest.mark.anyio
async def test_enforce_keeps_the_original_when_the_second_try_is_flagged_too() -> None:
    wf, _, args = make([ADDED, ADDED], FakeJudge(), "enforce")
    r = await wf.run(*args)
    assert (r.status, r.result_text, r.attempts) == ("fallback_original", DRAFT, 2)
    assert [v.check for v in r.validation.violations] == ["meaning_changed"]
    assert any("판정 모델" in w for w in r.warnings)


@pytest.mark.anyio
async def test_the_judge_only_sees_what_the_rules_passed() -> None:
    judge = FakeJudge()
    wf, _, args = make([BROKEN, GOOD], judge, "enforce")
    r = await wf.run(*args)
    assert r.status == "recommended" and r.attempts == 2
    assert judge.calls == [(DRAFT, GOOD.rewritten_text)]  # 규칙이 막은 1차는 보지 않는다
    assert "meaning_changed" not in {v.check for v in r.attempt_log[0].violations}


@pytest.mark.anyio
@pytest.mark.parametrize("mode", ["warn", "enforce"])
async def test_a_broken_judge_does_not_cost_the_user_a_result(mode: str) -> None:
    judge = FakeJudge(fail=True)
    wf, _, args = make([ADDED], judge, mode)
    r = await wf.run(*args)
    assert (r.status, r.attempts, r.warnings) == ("recommended", 1, [])  # 규칙 검증 결과를 따른다
    assert len(judge.calls) == 1


def test_flag_notes_are_readable_and_cover_every_label() -> None:
    assert all(flag_notes([name]) for name in LABELS)
    assert flag_notes(["fact_changed", "fact_added"]).count(";") == 1


def test_judge_info_needs_labels_and_a_threshold(tmp_path) -> None:
    with pytest.raises(ValueError, match="judge.json"):
        read_judge_info(tmp_path)
    info = {"version": "judge:x", "labels": list(LABELS), "max_len": 256}
    (tmp_path / "judge.json").write_text(json.dumps(info), encoding="utf-8")
    with pytest.raises(ValueError, match="threshold"):  # 문턱 없이 0.5로 돌리지 않는다
        read_judge_info(tmp_path)
    (tmp_path / "judge.json").write_text(json.dumps({**info, "threshold": 0.93}), encoding="utf-8")
    assert read_judge_info(tmp_path)["threshold"] == 0.93
    (tmp_path / "judge.json").write_text(
        json.dumps({**info, "labels": ["a", "b"], "threshold": 0.9}), encoding="utf-8"
    )
    with pytest.raises(ValueError, match="라벨"):
        read_judge_info(tmp_path)


def test_settings_need_a_model_dir_when_the_judge_is_on() -> None:
    assert Settings(_env_file=None).judge_mode == "off"
    with pytest.raises(ValueError, match="JUDGE_MODEL_DIR"):
        Settings(_env_file=None, judge_mode="enforce")
    assert Settings(_env_file=None, judge_mode="warn", judge_model_dir="models/judge").judge_mode == "warn"
