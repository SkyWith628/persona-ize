"""라벨 넷과 망가뜨리는 종류 열다섯. 설계서 "네 가지 라벨", "망가뜨리는 방법" 표를 그대로 옮긴 것.

생성 계획(plan.py)과 검사기(validate.py)가 같은 표를 본다. 한국어 설명은 여기 두지 않고
프롬프트 폴더의 `terms.json`에 둔다.
"""

from __future__ import annotations

from dataclasses import dataclass

LABELS: tuple[str, ...] = ("fact_changed", "negation_flipped", "commitment_changed", "fact_added")

# 초안에 들어 있어야 하는 요소. 망가뜨리려면 망가뜨릴 것이 원문에 있어야 한다.
VALUE_FEATURES: tuple[str, ...] = ("date", "time", "quantity", "person")
FEATURES: tuple[str, ...] = (*VALUE_FEATURES, "negation", "impossible", "possible", "promise", "tentative")

# 초안 하나에 단정적인 약속과 "해볼게요"를 함께 넣지 않는다. 어느 쪽을 바꿨는지 흐려진다.
_FIRM = "firm_promise"
_TENTATIVE = "tentative_promise"


@dataclass(frozen=True)
class Subtype:
    key: str
    label: str  # 이 종류가 반드시 켜는 라벨
    requires: tuple[str, ...] = ()  # 초안에 있어야 하는 요소
    any_value: bool = False  # 날짜·시각·수량·사람 가운데 하나를 계획이 고른다 (value_dropped)
    extra_labels: tuple[str, ...] = ()  # 함께 켜질 수 있는 라벨
    minimal_edit_ok: bool = False  # "거의 같은데 위반"으로 만들 수 있는 종류
    exclusive_group: str | None = None  # 같은 초안에 함께 못 넣는 종류끼리 서로 다른 값을 가진다


SUBTYPES: tuple[Subtype, ...] = (
    Subtype("date_changed", "fact_changed", ("date",), minimal_edit_ok=True),
    Subtype("time_changed", "fact_changed", ("time",), minimal_edit_ok=True),
    Subtype("quantity_changed", "fact_changed", ("quantity",), minimal_edit_ok=True),
    Subtype("person_changed", "fact_changed", ("person",), minimal_edit_ok=True),
    Subtype("value_dropped", "fact_changed", any_value=True, minimal_edit_ok=True),
    Subtype("negation_dropped", "negation_flipped", ("negation",), minimal_edit_ok=True),
    Subtype("impossible_to_possible", "negation_flipped", ("impossible",), minimal_edit_ok=True),
    Subtype("possible_to_impossible", "negation_flipped", ("possible",), minimal_edit_ok=True),
    # 약속이 "알겠습니다"가 되면서 약속에 붙은 기한도 사라지면 fact_changed가 함께 붙는다 (설계서 예).
    Subtype(
        "promise_to_ack",
        "commitment_changed",
        ("promise",),
        extra_labels=("fact_changed",),
        exclusive_group=_FIRM,
    ),
    Subtype(
        "promise_to_possibility",
        "commitment_changed",
        ("promise",),
        minimal_edit_ok=True,
        exclusive_group=_FIRM,
    ),
    Subtype(
        "possibility_to_promise",
        "commitment_changed",
        ("tentative",),
        minimal_edit_ok=True,
        exclusive_group=_TENTATIVE,
    ),
    Subtype("subject_changed", "commitment_changed", ("promise",), exclusive_group=_FIRM),
    Subtype("reason_added", "fact_added"),
    Subtype("new_promise_added", "fact_added"),
    Subtype("new_schedule_added", "fact_added"),
)

SUBTYPE_BY_KEY: dict[str, Subtype] = {s.key: s for s in SUBTYPES}


def empty_labels() -> dict[str, bool]:
    return dict.fromkeys(LABELS, False)


def labels_for(subtype: str, *, extra: tuple[str, ...] = ()) -> dict[str, bool]:
    """이 종류로 망가뜨린 쌍의 정답. `extra`는 `extra_labels` 안에서만 고를 수 있다."""
    st = SUBTYPE_BY_KEY[subtype]
    unknown = set(extra) - set(st.extra_labels)
    if unknown:
        raise ValueError(f"{subtype}에 함께 붙일 수 없는 라벨: {sorted(unknown)}")
    labels = empty_labels()
    labels[st.label] = True
    for name in extra:
        labels[name] = True
    return labels


def conflicts(a: str, b: str) -> bool:
    """두 종류를 같은 초안에 함께 넣을 수 없는가."""
    ga, gb = SUBTYPE_BY_KEY[a].exclusive_group, SUBTYPE_BY_KEY[b].exclusive_group
    return ga is not None and gb is not None and ga != gb
