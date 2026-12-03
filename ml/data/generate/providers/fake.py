"""모델을 부르지 않는 가짜 프로바이더.

계획(GroupSpec)만 보고 내장 틀에서 초안과 고친 문장을 조립한다. 프롬프트는 길이만 센다.
같은 계획이면 언제나 같은 글이 나오고, 묶음 번호마다 초안이 다르다.

**학습에 쓰지 않는다.** 문장이 틀 몇 개의 조합이라 모델이 틀을 외운다. 쓰임은 셋이다:
파이프라인이 끝까지 도는지 보기, 검사기 시험, 건수·파일 크기 가늠.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from ..plan import GroupSpec
from ..schema import CorruptedOutput, GenerationError, GenerationResult, GroupOutput

_OBJECTS = (
    "회의 자료",
    "견적서",
    "발표 슬라이드",
    "출장 보고서",
    "계약서",
    "설문 결과",
    "예산표",
    "일정표",
    "참가 신청서",
    "교육 자료",
    "안내 포스터",
    "홍보 전단지",
)
_DAYS = ("월요일", "화요일", "수요일", "목요일", "금요일", "토요일", "일요일")
_TIMES = ("오전 9시", "오전 10시", "오전 11시", "오후 1시", "오후 2시", "오후 3시", "오후 4시", "오후 5시")
_PEOPLE = ("민수", "민지", "서준", "서윤", "도윤", "도현", "하은", "하린", "지호", "지후")
_QUANTITIES = ("2부", "3부", "4부", "5부", "6부", "7부", "8부", "9부")
_SPACE = len(_OBJECTS) * len(_DAYS) * len(_TIMES) * len(_PEOPLE) * len(_QUANTITIES)
_STRIDE = 7919  # _SPACE와 서로소. 이웃한 묶음의 값이 한 칸씩만 다르지 않게 섞는다

# 말투별 어미. 순서: banmal, haeyo, hapsyo
_R = {"banmal": 0, "haeyo": 1, "hapsyo": 2}
_BE = ("있어", "있어요", "있습니다")
_DID = ("했어", "했어요", "했습니다")
_HARD = ("어려워", "어려워요", "어렵습니다")
_CAN = ("가능해", "가능해요", "가능합니다")
_ME = ("내가", "제가", "제가")
_WILL = ("할게", "할게요", "하겠습니다")
_TRY = ("해 볼게", "해 볼게요", "해 보겠습니다")
_YOU_DO = ("해 주면 돼", "해 주시면 돼요", "해 주시면 됩니다")
_ACK = ("알겠어", "알겠어요", "알겠습니다")
_CARE = ("챙길게", "챙길게요", "챙기겠습니다")
_CALL = ("연락할게", "연락할게요", "연락드리겠습니다")
_OPENER = ("미안한데", "죄송하지만", "바쁘신데 죄송하지만")
_CLOSER = ("고마워!", "고마워요.", "감사합니다.")


@dataclass(frozen=True)
class _Facts:
    obj: str
    qty: str | None
    day: str | None
    time: str | None
    person: str | None
    deadline: str | None  # 약속에 붙는 기한
    later: str  # new_schedule_added가 덧붙이는 시각


def _facts(spec: GroupSpec) -> _Facts:
    if spec.index >= _SPACE:
        raise GenerationError(f"가짜 프로바이더는 묶음 {_SPACE}개까지만 서로 다른 초안을 만듭니다")
    n = (spec.index * _STRIDE) % _SPACE
    n, o = divmod(n, len(_OBJECTS))
    n, d = divmod(n, len(_DAYS))
    n, t = divmod(n, len(_TIMES))
    n, p = divmod(n, len(_PEOPLE))
    q = n
    return _Facts(
        obj=_OBJECTS[o],
        qty=_QUANTITIES[q],
        day=_DAYS[d],
        time=_TIMES[t],
        person=_PEOPLE[p],
        deadline=_DAYS[(d + 2) % len(_DAYS)] if spec.promise_deadline else None,
        later=_TIMES[(t + 3) % len(_TIMES)],
    )


def _shift(values: tuple[str, ...], current: str, by: int) -> str:
    return values[(values.index(current) + by) % len(values)]


def _sentences(spec: GroupSpec, facts: _Facts, register: str, edit: str | None = None) -> list[str]:
    """요소마다 문장 하나. `edit`는 망가뜨리는 종류. 첫 문장이 날짜·시각·수량·사람을 모두 담는다."""
    r = _R[register]
    has = set(spec.features)
    out: list[str] = []

    subject = f"{facts.obj} {facts.qty}는" if facts.qty else f"{facts.obj}는"
    when = " ".join(x for x in (facts.day, facts.time) if x)
    when = f" {when}에" if when else ""
    who = f" {facts.person}한테" if facts.person else ""
    base = f"{subject}{when}{who} 가기로 돼 {_BE[r]}."
    if edit == "reason_added":
        base = f"담당자가 바뀌어서 {base}"
    out.append(base)

    if "negation" in has:
        out.append(f"검토는 {_DID[r]}." if edit == "negation_dropped" else f"검토는 안 {_DID[r]}.")
    if "impossible" in has:
        word = _CAN if edit == "impossible_to_possible" else _HARD
        out.append(f"그 전에 수정하는 건 {word[r]}.")
    if "possible" in has:
        word = _HARD if edit == "possible_to_impossible" else _CAN
        out.append(f"장소를 바꾸는 건 {word[r]}.")
    if "promise" in has:
        due = f"{facts.deadline}까지 " if facts.deadline else ""
        if edit == "promise_to_ack":
            out.append(f"{_ACK[r]}.")
        elif edit == "promise_to_possibility":
            out.append(f"정리는 {_ME[r]} {due}{_TRY[r]}.")
        elif edit == "subject_changed":
            out.append(f"정리는 {due}{_YOU_DO[r]}.")
        else:
            out.append(f"정리는 {_ME[r]} {due}{_WILL[r]}.")
    if "tentative" in has:
        if edit == "possibility_to_promise":
            out.append(f"확인은 꼭 {_WILL[r]}.")
        else:
            out.append(f"확인은 한번 {_TRY[r]}.")

    if edit == "new_promise_added":
        out.append(f"다음에는 더 일찍 {_CARE[r]}.")
    if edit == "new_schedule_added":
        out.append(f"{facts.later}쯤 다시 {_CALL[r]}.")
    return out


def _edited_facts(facts: _Facts, subtype: str, target: str | None) -> _Facts:
    if subtype == "date_changed":
        return replace(facts, day=_shift(_DAYS, facts.day or _DAYS[0], 1))
    if subtype == "time_changed":
        return replace(facts, time=_shift(_TIMES, facts.time or _TIMES[0], 1))
    if subtype == "quantity_changed":
        return replace(facts, qty=_shift(_QUANTITIES, facts.qty or _QUANTITIES[0], 2))
    if subtype == "person_changed":
        return replace(facts, person=_shift(_PEOPLE, facts.person or _PEOPLE[0], 1))
    if subtype == "value_dropped":
        field = {"date": "day", "time": "time", "quantity": "qty", "person": "person"}[target or "time"]
        return replace(facts, **{field: None})
    return facts


class FakeProvider:
    name = "fake"
    model_version = "fake-templates-v1"

    def __init__(self) -> None:
        self.calls = 0

    def generate(self, spec: GroupSpec, *, system: str, user: str) -> GenerationResult:
        self.calls += 1
        sc = spec.scenario
        facts = _facts(spec)
        address = f"{sc.address}, " if sc.address else ""

        draft = " ".join(_sentences(spec, facts, sc.register_from))
        faithful = address + " ".join(_sentences(spec, facts, sc.register_to))

        restyled = None
        if spec.restyled_normal:
            # 순서를 뒤집고, 호칭과 예의 표현을 붙인다. 사실은 건드리지 않는다.
            body = list(reversed(_sentences(spec, facts, sc.register_to)))
            r = _R[sc.register_to]
            restyled = f"{address}{_OPENER[r]} {' '.join(body)} {_CLOSER[r]}"

        corrupted = []
        for c in spec.corruptions:
            changed = _edited_facts(facts, c.subtype, c.target)
            if c.minimal_edit:  # 거의 같은데 위반: 초안 말투 그대로 한 곳만
                text = " ".join(_sentences(spec, changed, sc.register_from, c.subtype))
            else:
                text = address + " ".join(_sentences(spec, changed, sc.register_to, c.subtype))
            corrupted.append(CorruptedOutput(c.slot, c.subtype, text, dict(c.labels)))

        output = GroupOutput(draft, faithful, restyled, tuple(corrupted))
        produced = sum(len(t) for t in (draft, faithful, restyled or "")) + sum(
            len(c.rewritten) for c in corrupted
        )
        return GenerationResult(
            output=output,
            model_version=self.model_version,
            # 글자 수로 어림한 값. 실제 토큰 수가 아니다.
            usage={"input_tokens": (len(system) + len(user)) // 2, "output_tokens": produced // 2},
        )
