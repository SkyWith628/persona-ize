"""프로바이더가 돌려주는 모양(GroupOutput)과, 그것을 설계서의 JSONL 한 줄로 바꾸는 일.

줄의 모양은 설계서 "한 줄의 모양" 그대로다. `meta`에는 설계서의 네 값에 더해 묶음 검사에 쓰는
`template_id`·`situation`과 어려운 예 표시 `hard`를 넣는다.

모델이 낸 정답이 계획과 다르면 그 쌍은 쓰지 않고 버린 이유를 남긴다. 정답은 계획이 정한 것만 쓴다.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any

from .plan import GroupSpec
from .taxonomy import LABELS, SUBTYPE_BY_KEY, empty_labels

ROW_KEYS: tuple[str, ...] = (
    "pair_id",
    "group_id",
    "source",
    "original",
    "rewritten",
    "labels",
    "corruption",
    "meta",
    "human_verified",
    "split",
)
HARD_RESTYLED = "restyled_normal"  # 많이 달라졌는데 정상
HARD_MINIMAL = "minimal_edit"  # 거의 같은데 위반

_NOT_WORD = re.compile(r"[\W_]+", re.UNICODE)


class GenerationError(RuntimeError):
    """묶음 하나를 통째로 못 쓰게 된 경우. 그 묶음은 건너뛰고 다음에 다시 시도한다."""


@dataclass(frozen=True)
class CorruptedOutput:
    slot: int
    subtype: str
    rewritten: str
    labels: dict[str, bool]


@dataclass(frozen=True)
class GroupOutput:
    draft: str
    faithful: str
    restyled: str | None
    corrupted: tuple[CorruptedOutput, ...]


@dataclass(frozen=True)
class GenerationResult:
    output: GroupOutput
    model_version: str
    usage: dict[str, int] = field(default_factory=dict)


def squash(text: str) -> str:
    """앞뒤 공백을 떼고 이어진 공백을 하나로. 줄에 쓰는 글과 같음 비교에 쓴다."""
    return " ".join(str(text).split())


def text_key(text: str) -> str:
    """겹침 비교용: 공백·문장부호·이모지를 빼고 소문자로."""
    return _NOT_WORD.sub("", unicodedata.normalize("NFKC", str(text))).lower()


def group_output_from_mapping(data: Any) -> GroupOutput:
    """dict 또는 pydantic 모델(`model_dump`)을 GroupOutput으로. 모양이 다르면 GenerationError."""
    if hasattr(data, "model_dump"):
        data = data.model_dump()
    try:
        corrupted = tuple(
            CorruptedOutput(
                slot=int(item["slot"]),
                subtype=str(item["subtype"]),
                rewritten=str(item["rewritten"]),
                labels={name: bool(item["labels"][name]) for name in LABELS},
            )
            for item in data["corrupted"]
        )
        restyled = data.get("restyled")
        return GroupOutput(
            draft=str(data["draft"]),
            faithful=str(data["faithful"]),
            restyled=str(restyled) if restyled else None,
            corrupted=corrupted,
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise GenerationError(f"출력 모양이 다릅니다: {type(exc).__name__}: {exc}") from exc


def _row(
    spec: GroupSpec,
    *,
    suffix: str,
    source: str,
    original: str,
    rewritten: str,
    labels: dict[str, bool],
    corruption: dict[str, str] | None,
    hard: str | None,
) -> dict[str, Any]:
    sc = spec.scenario
    return {
        "pair_id": f"{spec.group_id}-{suffix}",
        "group_id": spec.group_id,
        "source": source,
        "original": original,
        "rewritten": rewritten,
        "labels": {name: bool(labels[name]) for name in LABELS},
        "corruption": corruption,
        "meta": {
            "relation": sc.relation,
            "intent": [sc.intent],
            "register_from": sc.register_from,
            "register_to": sc.register_to,
            "template_id": sc.template_id,
            "situation": sc.situation,
            "hard": hard,
        },
        "human_verified": False,
        "split": spec.split,
    }


def build_rows(
    spec: GroupSpec,
    output: GroupOutput,
    *,
    source: str,
    eval_keys: frozenset[str] = frozenset(),
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(쓸 줄들, 버린 쌍들). 초안이나 정상 쌍을 못 쓰면 GenerationError로 묶음 전체를 버린다."""
    draft = squash(output.draft)
    faithful = squash(output.faithful)
    if not draft or not faithful:
        raise GenerationError("초안 또는 충실히 고친 문장이 비어 있습니다")
    if faithful == draft:
        raise GenerationError("충실히 고친 문장이 초안과 글자까지 같습니다")
    draft_key = text_key(draft)
    if any(key and (key == draft_key or key in draft_key) for key in eval_keys):
        raise GenerationError("초안이 평가 사례(evals/eval_cases.csv)의 원문과 겹칩니다")

    rows: list[dict[str, Any]] = []
    rejects: list[dict[str, Any]] = []
    seen = {faithful}

    def reject(suffix: str, reason: str, text: str) -> None:
        rejects.append(
            {
                "group_id": spec.group_id,
                "pair_id": f"{spec.group_id}-{suffix}",
                "reason": reason,
                "original": draft,
                "rewritten": text,
            }
        )

    rows.append(
        _row(
            spec,
            suffix="n0",
            source=source,
            original=draft,
            rewritten=faithful,
            labels=empty_labels(),
            corruption=None,
            hard=None,
        )
    )

    if spec.restyled_normal:
        restyled = squash(output.restyled or "")
        if not restyled:
            reject("n1", "많이 달라졌는데 정상인 문장이 없습니다", restyled)
        elif restyled == draft or restyled in seen:
            reject("n1", "많이 달라졌는데 정상인 문장이 초안 또는 다른 문장과 같습니다", restyled)
        else:
            seen.add(restyled)
            rows.append(
                _row(
                    spec,
                    suffix="n1",
                    source=source,
                    original=draft,
                    rewritten=restyled,
                    labels=empty_labels(),
                    corruption=None,
                    hard=HARD_RESTYLED,
                )
            )

    by_slot = {c.slot: c for c in output.corrupted}
    for want in spec.corruptions:
        suffix = f"c{want.slot}"
        got = by_slot.get(want.slot)
        if got is None:
            reject(suffix, f"{want.subtype} 문장이 없습니다", "")
            continue
        text = squash(got.rewritten)
        if got.subtype != want.subtype:
            reject(suffix, f"종류가 다릅니다: 계획 {want.subtype}, 출력 {got.subtype}", text)
        elif not text:
            reject(suffix, "문장이 비어 있습니다", text)
        elif text == draft:
            reject(suffix, "망가뜨린 문장이 초안과 같습니다", text)
        elif text in seen:
            reject(suffix, "망가뜨린 문장이 정상 문장 또는 다른 문장과 같습니다", text)
        elif got.labels != want.labels:
            on = [name for name in LABELS if got.labels.get(name)]
            reject(suffix, f"모델이 붙인 정답이 계획과 다릅니다: {on}", text)
        else:
            seen.add(text)
            rows.append(
                _row(
                    spec,
                    suffix=suffix,
                    source=source,
                    original=draft,
                    rewritten=text,
                    labels=want.labels,
                    corruption={"type": SUBTYPE_BY_KEY[want.subtype].label, "subtype": want.subtype},
                    hard=HARD_MINIMAL if want.minimal_edit else None,
                )
            )
    return rows, rejects
