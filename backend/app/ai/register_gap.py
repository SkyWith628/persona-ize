"""목표(저장된 설정)와 관찰(말투 프로필)의 차이. 순수 함수, 모델 호출 없음.

두 곳이 같은 규칙을 쓴다: 첨삭 응답의 경고 문장(`services/rewrite_service.persona_register_warnings`)과
그래프의 말투 층(`graph/style_layer.py`의 `StyleGap`). 규칙을 한쪽에만 고치면 같은 상대에 대해 화면과
그래프가 다른 말을 하게 되므로 여기 한 곳에 둔다.

규칙 (graph-redesign 5.2)
- 호칭: 현재 호칭 구간(1회뿐이어도)이 설정의 호칭과 다를 때. 설정에 호칭이 없으면 `address_missing`,
  있는데 다른 말이면 `address_differs`. 이름만 덧붙은 차이('서연 파트장님' / '파트장님')는 같다고 본다.
- 말투: 확정된 현재 말투와 설정의 격식이 **반말/존댓말 경계**에서 갈릴 때만 `speech_side`. 합쇼체와
  해요체의 차이는 차이로 보지 않는다(자연스러운 존댓말은 둘을 섞는다). 최근 메시지에 두 단계가 섞여
  있으면(`two_valued`) 상황별 말투일 수 있어 말하지 않는다.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from app.ai.register import RegisterProfile, level_of_formality, polite
from app.domain.persona import PersonaSettings

GapKind = Literal["address_missing", "address_differs", "speech_side"]


@dataclass(frozen=True)
class Gap:
    """목표와 관찰이 어긋난 점 하나.

    `observed`·`target`은 호칭이면 호칭 문자열(설정에 없으면 빈 문자열), 말투면 단계 값
    (hapsyo / haeyo / hae — `target`은 설정의 격식이 뜻하는 단계). `count`는 관찰된 메시지 수.
    """

    kind: GapKind
    observed: str
    target: str
    count: int


def same_address(observed: str, saved: str) -> bool:
    """관찰된 호칭과 설정의 호칭이 같은 말인가. 띄어쓰기·쉼표는 무시하고, 한쪽이 다른 쪽을 품으면 같다고 본다.

    '서연 파트장님'과 '파트장님'처럼 이름만 덧붙은 차이를 차이로 보지 않으려는 것이다.
    """
    a = "".join(observed.replace(",", " ").split())
    b = "".join(saved.replace(",", " ").split())
    return bool(a) and bool(b) and (a in b or b in a)


def persona_gaps(profile: RegisterProfile, persona: PersonaSettings) -> list[Gap]:
    """설정과 프로필이 어긋나는 점. 순서는 호칭 → 말투 (경고 문장의 순서와 같다)."""
    out: list[Gap] = []
    address = profile.current_address
    if address is not None and address.value.strip():
        saved = (persona.address_term or "").strip()
        if not saved:
            out.append(Gap("address_missing", address.value, "", address.count))
        elif not same_address(address.value, saved):
            out.append(Gap("address_differs", address.value, saved, address.count))
    speech = profile.current_speech
    if speech is not None and speech.status == "confirmed" and not profile.two_valued:
        wanted = level_of_formality(persona.formality)
        observed, setting = polite(speech.value), polite(wanted)
        if observed is not None and setting is not None and observed != setting:
            out.append(Gap("speech_side", speech.value, wanted, speech.count))
    return out
