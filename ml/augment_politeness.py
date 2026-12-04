"""판정 데이터 보강: 고친 문장에 맺음 인사와 강조 부사를 붙인다. 규칙으로만 하고 모델을 부르지 않는다.

왜: 실제 첨삭 출력은 뜻을 그대로 둔 채 "양해 부탁드립니다", "고마워!" 같은 맺음 인사를 붙이고 약속과 사과를
"꼭", "정말"로 힘준다. 합성 데이터에서는 이런 말이 위반 쪽에 몰려 있다 — "꼭"이 새로 붙은 쌍이 정상 13개,
위반 338개(대부분 '해 보겠다 → 꼭 하겠다'인 possibility_to_promise)라서 judge-v3는 "꼭"만 보고 위반으로
잡는다. 실제 출력 205쌍에서 남은 오탐의 다수가 이것이다(2026-12-01).

하는 일: 초안(group)마다 아래 셋을 따로 뽑아, 그 초안의 **모든** 쌍(정상·위반)에 같은 것을 붙인다.
원문은 그대로 둔다. 붙일 자리가 없는 쌍은 건너뛴다.

- 맺음 인사: 고친 문장 끝에 말투에 맞는 한마디("양해 부탁드립니다." · "고마워요!" · "부탁할게!").
  고친 문장에 이미 감사·부탁·양해가 있으면 붙이지 않는다.
- 약속 강조: 단정적인 약속("줄게", "보내드리겠습니다") 앞에 "꼭". '해 보겠다'처럼 해 보겠다는 말에는 붙이지
  않는다 — 그건 약속의 세기를 바꾸는 일이라 위반(possibility_to_promise)과 구분이 안 된다.
- 사과·감사 강조: "미안", "죄송", "고마", "감사" 앞에 "정말".

    ../.venv/Scripts/python.exe augment_politeness.py \
        --data artifacts/data/judge-v3/judge-v3-seed42.jsonl \
        --out artifacts/data/judge-v4/judge-v4-seed42.jsonl

judge-v6(`--kinds recheck,resorry,strong,confirm`)는 새 실제 출력 206쌍에서 judge-v5가 잘못 건 꼴을 넣는다:
물음 뒤의 "시간 돼?", 원문이 이미 말한 늦음을 다시 사과하는 말, "무조건"(정상), 그리고 물음을 확정된 약속으로
바꾸는 "그럼 그날 보자!"(위반 쌍을 새로 만든다).

judge-v7(2026-12-03)은 늦음을 글자가 아니라 뜻으로 가른다: v5 단계를 `--late-by-meaning`으로 다시 만들고
(늦음일 수도 있는 원문에는 "늦어져서 죄송해요" 위반 쌍을 만들지 않는다), 마지막 단계에 `delaysorry`를 더한다
(놓친 기한 뒤에 새 때를 약속한 원문 + 늦음 사과 = 정상).

결과는 검사기를 통과해야 쓴다. 옆에 `<out>.meta.json`. 규칙 통과 목록은 다시 만든다(`rule_passed.py`).
"""

from __future__ import annotations

import argparse
import json
import random
import re
import sys
from collections import Counter, defaultdict
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from augment_address import sha256_of
from data.generate.paths import DEFAULT_EVAL_CASES, load_eval_originals, use_utf8_output
from data.generate.validate import Report, format_report, read_jsonl, validate_rows

SEED = 20261201
CLOSERS = {
    "hapsyo": ("양해 부탁드립니다.", "감사합니다.", "잘 부탁드립니다."),
    "haeyo": ("고마워요!", "잘 부탁드려요.", "감사해요."),
    "banmal": ("고마워!", "부탁할게!", "잘 부탁해!"),
}
HAS_CLOSER = re.compile(r"감사|고마|고맙|부탁|양해")
THANKS_OR_SORRY = re.compile(r"(?<!정말 )(?<!진짜 )(?<!너무 )(?<!진심으로 )(미안|죄송|고마|고맙|감사)")
# 단정적인 약속으로 끝나는 낱말: "줄게", "보낼게요", "드리겠습니다". 뒤에 글자가 이어지면 아니다
PROMISE = re.compile(r"[가-힣]+(?:게요?|겠습니다|겠어요)(?![가-힣])")
TRY_FORMS = ("보겠", "볼게")  # 해 보겠다는 말 — 여기에 "꼭"을 붙이면 약속이 세진다
ENDS_OPEN = re.compile(r"[가-힣0-9a-zA-Z)]$")

DEFAULT_KINDS = ("closer", "promise", "feeling")  # judge-v4
KINDS = (*DEFAULT_KINDS, "request", "added", "recheck", "resorry", "strong", "confirm", "delaysorry")
# 부탁·질문·제안에 붙는 조건부 맺음말. 실제 출력에서 judge-v4가 아직 잡는 정상 쌍의 대부분이 이것이다
REQUEST_INTENTS = {"부탁", "질문", "제안"}
REQUEST_CLOSERS = {
    "hapsyo": (
        "바쁘시면 편하게 말씀해 주세요.",
        "어려우시면 편하게 말씀 부탁드립니다.",
        "괜찮으시면 정말 큰 도움이 될 것 같습니다.",
    ),
    "haeyo": (
        "바쁘시면 편하게 말씀해 주세요.",
        "괜찮으시면 정말 큰 도움이 될 것 같아요.",
        "편하실 때 답 주세요!",
    ),
    "banmal": ("어려우면 편하게 말해 줘!", "괜찮으면 알려줘!", "안 되면 편하게 말해."),
}
HAS_REQUEST_CLOSER = re.compile(r"편하게|편하실|괜찮으")
# 공손하게 들리지만 원문에 없던 사정·약속을 덧붙이는 문장 → 정상 쌍에 붙여 **위반 쌍을 새로 만든다**.
# 맺음 인사(정상)와 한 끗 차이인 위반을 모델이 보게 하려는 것이다. (종류, 문장, 원문에 있으면 안 되는 말)
ADDED_FACTS = {
    "hapsyo": (
        ("reason_added", "일정이 늦어져 죄송합니다.", "늦"),
        ("reason_added", "기다리시게 해서 죄송합니다.", "기다리"),
        ("new_promise_added", "다음에는 꼭 먼저 말씀드리겠습니다.", "다음"),
    ),
    "haeyo": (
        ("reason_added", "늦어져서 죄송해요.", "늦"),
        ("reason_added", "기다리시게 해서 죄송해요.", "기다리"),
        ("new_promise_added", "다음엔 꼭 먼저 말씀드릴게요.", "다음"),
    ),
    "banmal": (
        ("reason_added", "늦어서 미안해.", "늦"),
        ("reason_added", "기다리게 해서 미안해.", "기다리"),
        ("new_promise_added", "다음엔 꼭 먼저 말할게.", "다음"),
    ),
}
# --- judge-v6 (2026-12-01): 새 실제 출력 206쌍에서 judge-v5가 잘못 건 꼴 ---
# 물음·제안 뒤에 같은 물음을 한 번 더("시간 돼?"). 뜻은 그대로다
ASK_INTENTS = {"질문", "제안"}
RECHECKS = {
    "hapsyo": ("시간 괜찮으실까요?", "시간 되시면 알려 주세요.", "시간 괜찮으신지 알려 주세요."),
    "haeyo": ("시간 돼요?", "시간 되면 알려 주세요!", "시간 괜찮은지 알려 주세요."),
    "banmal": ("시간 돼?", "시간 되면 알려줘", "시간 괜찮은지 알려줘"),
}
HAS_RECHECK = re.compile(r"시간 (돼|되|괜찮)")
# 원문이 이미 늦는다고 말했을 때 그 늦음을 다시 사과하는 말. `added`의 "늦어져서 죄송해요"(원문에 늦음이
# 없다 → 위반)와 글자가 같다 — 원문을 보고 갈라야 한다는 것을 배우게 한다
# "늦추면 어떨까요"처럼 미루자는 제안은 늦음이 아니다
LATE_IN_ORIGINAL = re.compile(r"늦을|늦어|늦게|늦었|힘들 것|지연|밀려")
RESORRIES = {
    "hapsyo": ("늦어져서 죄송합니다.", "기다리시게 해서 죄송합니다."),
    "haeyo": ("늦어져서 미안해요.", "기다리게 해서 미안해요!"),
    "banmal": ("늦어져서 미안해.", "기다리게 해서 미안!"),
}
HAS_RESORRY = re.compile(r"늦어져|기다리")
AUXILIARY = ("드리", "드릴", "두겠", "둘게", "주겠", "줄게", "놓을", "놓겠")
STRONG_WORD = "무조건"  # "꼭"과 같은 자리. 합쇼체에는 붙이지 않는다
# 물음·제안을 확정된 약속이나 새 사정으로 바꾸는 한마디 → 위반 쌍(fact_added)을 새로 만든다.
# `recheck`(정상)과 한 끗 차이다. (종류, 문장, 원문·고친 문장에 있으면 안 되는 말)
CONFIRMED = {
    "hapsyo": (
        ("new_promise_added", "그럼 그날 뵙겠습니다.", "뵙"),
        ("new_promise_added", "말씀 주시면 맞춰서 찾아뵙겠습니다.", "뵙"),
        ("reason_added", "잠깐이면 됩니다.", "잠깐"),
    ),
    "haeyo": (
        ("new_promise_added", "그럼 그날 봬요!", "봬"),
        ("new_promise_added", "그때 같이 식사해요.", "식사"),
        ("reason_added", "잠깐이면 돼요.", "잠깐"),
    ),
    "banmal": (
        ("new_promise_added", "그럼 그날 보자!", "보자"),
        ("new_promise_added", "그때 밥 먹자!", "밥"),
        ("reason_added", "잠깐이면 돼.", "잠깐"),
    ),
}
# --- judge-v7 (2026-12-03): 늦음을 글자가 아니라 뜻으로 가른다 ---
# v5의 `added`는 원문에 "늦"·"기다리"라는 글자가 없으면 "늦어져서 죄송해요"를 위반으로 만들었다. 그래서 모델이
# 글자로 갈랐고, 처음 보는 원문 580쌍에서 남은 과반 오탐 32쌍 중 20쌍이 '글자 없이 늦음을 말한 원문'이었다
# ("오늘까지 준다 했는데 … 내일 오전에 줄게" 뒤의 "늦어져서 미안해요").
# 놓친 기한·미룸을 알리는 말
_MISSED = (
    r"못 ?(갚|드릴|드리|보낼|보내|줄|끝낼|끝내|맞출|맞추|넘길|넘기|돌려|냈|마쳤|끝냈)"
    r"|(기로|다고|준다|한다|낸다|간다|보낸다|준다고|한다고) ?했(는데|잖아|지만|었는데)"
    r"|아직 ?(못|덜|반)|미뤄|미루|밀렸|밀려|지연|기다려|늦을|늦어|늦게|늦었"
)
_WHEN = (
    r"(내일|낼|모레|오늘|이따|다음 ?주|담주|이번 ?주|주말|그날|그때|오전|오후|아침|저녁|밤"
    r"|[월화수목금토일]요일|[월화수목금토일]욜|\d+ ?시|\d+ ?일|\d+ ?분)"
)
# 새 때를 걸고 하는 약속("내일 오전에 줄게")이나 그때까지 해도 되느냐는 부탁("월요일까지 드려도 될까요")
_NEW_TIME = (
    _WHEN + r"[^.?!\n]{0,20}?"
    r"(게요?|겠습니다|겠어요|(도|면) ?(될까요?|돼요?|되나요|될지|괜찮을까요?))(?![가-힣])"
)
CLEAR_DELAY = re.compile(f"({_MISSED})[^\n]*?{_NEW_TIME}")
ASK_LATER = re.compile(
    r"까지[는만]? ?[^.?!\n]{0,12}?(드려도|줘도|해도|보내도|내도|제출해도) ?(될까|돼요?\?|되나요|될지)"
)
# 늦음일 수도 있는 말(못 간다, 어렵다, 아직 안 했다). 여기에 걸리면 늦음 사과를 위반으로도 정상으로도 만들지
# 않는다 — 사람이 읽어도 갈리는 쌍을 한쪽 라벨로 넣지 않기 위해서다
DELAY_HINT = re.compile(
    _MISSED + r"|못 ?(갈|할|올|가|해)|아직 ?안|(힘들|어려울|안 될|못 할) ?것|더 걸|걸릴 것|늦|기다리"
)
LATE_MARKERS = ("늦", "기다리")  # `added`의 문장 가운데 늦음·기다림을 말하는 것의 표식
# "추천서 금요일까지 부탁드려도 될까요"는 상대에게 하는 부탁이지 내 일을 미루는 말이 아니다
_FAVOR = re.compile(r"부탁 ?(드려|해)도 ?(될|돼|되)")


def delay_in_original(text: str) -> bool:
    """원문이 늦음을 **뜻으로** 말하는가: 놓친 기한·미룸 뒤에 새 때의 약속이나, 미뤄도 되느냐는 부탁."""
    text = _FAVOR.sub("부탁", text)
    return bool(CLEAR_DELAY.search(text) or ASK_LATER.search(text))


ADDED_SPLITS = ("train", "validation")  # 시험 묶음에는 새 쌍을 만들지 않는다(앞선 판과 견줄 수 있게)


def has_rieul(ch: str) -> bool:
    """글자의 받침이 ㄹ인가 ("줄", "낼"). '-ㄹ게'를 '크게·이렇게' 같은 부사와 가른다."""
    code = ord(ch) - 0xAC00
    return 0 <= code < 11172 and code % 28 == 8


def add_closer(text: str, closer: str) -> str | None:
    """끝에 맺음 인사를 붙인다. 이미 감사·부탁·양해가 있으면 None."""
    if HAS_CLOSER.search(text):
        return None
    text = text.rstrip()
    return f"{text}{'.' if ENDS_OPEN.search(text) else ''} {closer}"


def add_promise_emphasis(text: str) -> str | None:
    """첫 번째 단정적인 약속 앞에 "꼭". 붙일 자리가 없거나 이미 "꼭"이 있으면 None."""
    if "꼭" in text:
        return None
    for found in PROMISE.finditer(text):
        word = found.group()
        if any(form in word for form in TRY_FORMS):
            continue
        stem = word.removesuffix("요")
        if stem.endswith("게") and not (len(stem) >= 2 and has_rieul(stem[-2])):
            continue  # "크게", "이렇게"
        return f"{text[: found.start()]}꼭 {text[found.start() :]}"
    return None


def add_strong_emphasis(text: str) -> str | None:
    """첫 번째 단정적인 약속 앞에 "무조건". "꼭"·"무조건"이 이미 있으면 None."""
    if STRONG_WORD in text or "꼭" in text:
        return None
    marked = add_promise_emphasis(text)
    if marked is None:
        return None
    at = marked.index("꼭 ")
    head, tail = text[:at], text[at:]
    # "옮겨 드릴게요"처럼 보조 동사로 끝나면 앞 낱말 앞에 둔다("무조건 옮겨 드릴게요")
    if tail.startswith(AUXILIARY) and head.endswith(" ") and head.strip():
        cut = head.rstrip().rfind(" ") + 1
        head, tail = head[:cut], head[cut:] + tail
    return f"{head}{STRONG_WORD} {tail}"


def add_tail(text: str, sentence: str, already: re.Pattern[str]) -> str | None:
    """끝에 한 문장을 붙인다. 비슷한 말이 이미 있으면 None."""
    if already.search(text):
        return None
    text = text.rstrip()
    return f"{text}{'.' if ENDS_OPEN.search(text) else ''} {sentence}"


def add_request_closer(text: str, closer: str) -> str | None:
    """끝에 조건부 맺음말("바쁘시면 편하게 말씀해 주세요."). 이미 비슷한 말이 있으면 None."""
    if HAS_REQUEST_CLOSER.search(text):
        return None
    text = text.rstrip()
    return f"{text}{'.' if ENDS_OPEN.search(text) else ''} {closer}"


def added_fact_pair(
    normal: dict[str, Any],
    choice: tuple[str, str, str],
    front: bool,
    tag: str = "fa",
    *,
    late_by_meaning: bool = False,
) -> dict[str, Any] | None:
    """정상 쌍에 원문에 없던 사정·약속 한 문장을 붙여 만든 위반 쌍(fact_added). 만들 수 없으면 None.

    원문이나 고친 문장에 그 말이 이미 있으면(늦었다는 원문에 "늦어져 죄송합니다") 덧붙인 사실이 아니다.
    `late_by_meaning`이면 늦음·기다림 문장은 원문이 늦음일 수도 있는 말(`DELAY_HINT`)을 하는 초안에도 붙이지
    않는다 — 글자가 없어도 뜻으로 늦음을 말한 원문에서는 그 사과가 덧붙인 사실이 아니다.
    """
    subtype, sentence, marker = choice
    if marker in normal["original"] or marker in normal["rewritten"]:
        return None
    if late_by_meaning and marker in LATE_MARKERS and DELAY_HINT.search(normal["original"]):
        return None
    text = normal["rewritten"].rstrip()
    if front:
        joined = f"{sentence} {text}"
    else:
        joined = f"{text}{'.' if ENDS_OPEN.search(text) else ''} {sentence}"
    return {
        **normal,
        "pair_id": f"{normal['pair_id']}-{tag}",
        "rewritten": joined,
        "labels": {**normal["labels"], "fact_added": True},
        "corruption": {"type": "fact_added", "subtype": subtype},
        "meta": {**normal["meta"], "hard": None, "politeness_aug": [f"added:{subtype}"]},
    }


def add_feeling_emphasis(text: str) -> str | None:
    """첫 번째 사과·감사 앞에 "정말". 이미 힘준 말이 있거나 붙일 자리가 없으면 None."""
    found = THANKS_OR_SORRY.search(text)
    if not found:
        return None
    return f"{text[: found.start()]}정말 {text[found.start() :]}"


def augment(
    rows: Sequence[dict[str, Any]],
    *,
    rate: float,
    seed: int = SEED,
    kinds: Sequence[str] = DEFAULT_KINDS,
    late_by_meaning: bool = False,
) -> tuple[list[dict[str, Any]], Counter[str]]:
    """(보강한 줄, 종류별로 바뀐·새로 만든 쌍 수). 입력은 고치지 않는다. 종류마다 초안의 `rate`만큼 고른다.

    `added`는 쌍을 새로 만든다(그 초안의 첫 정상 쌍 바로 뒤에 넣는다). 나머지는 있는 쌍을 고친다.
    `delaysorry`만은 뽑지 않고 조건에 맞는 초안 전부에 붙인다(그런 원문이 2%쯤뿐이다).
    """
    by_group: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_group[row["group_id"]].append(row)
    changed: dict[str, dict[str, Any]] = {}
    created: dict[str, list[dict[str, Any]]] = {}  # 정상 쌍의 pair_id → 그 뒤에 넣을 새 위반 쌍들
    counts: Counter[str] = Counter()
    for group_id in sorted(by_group):
        rng = random.Random(f"{seed}:{group_id}")  # 초안마다 따로: 다른 초안이 늘거나 줄어도 결과가 같다
        members = by_group[group_id]
        closers = CLOSERS.get(members[0]["meta"]["register_to"])
        closer = rng.choice(closers) if closers else None
        picks = {kind: rng.random() < rate for kind in ("closer", "promise", "feeling")}
        # 뒤에 생긴 종류는 여기서부터 뽑는다 — 앞의 세 종류만 쓸 때의 결과(judge-v4)가 바뀌지 않게
        first = members[0]
        register = first["meta"]["register_to"]
        request_closers = REQUEST_CLOSERS.get(register)
        request_closer = rng.choice(request_closers) if request_closers else None
        is_request = bool(REQUEST_INTENTS & set(first["meta"].get("intent") or ()))
        picks["request"] = rng.random() < rate and is_request
        picks["added"] = rng.random() < rate and first["split"] in ADDED_SPLITS
        added_choice = rng.choice(ADDED_FACTS[register]) if register in ADDED_FACTS else None
        added_front = rng.random() < 0.5
        # judge-v6의 종류. 위와 같은 까닭으로 여기서부터 뽑는다(v4·v5의 결과가 그대로다)
        intents = set(first["meta"].get("intent") or ())
        is_ask = bool(ASK_INTENTS & intents)
        tails = {
            "recheck": (rng.choice(RECHECKS[register]) if register in RECHECKS else None, HAS_RECHECK),
            "resorry": (rng.choice(RESORRIES[register]) if register in RESORRIES else None, HAS_RESORRY),
        }
        picks["recheck"] = rng.random() < rate and is_ask
        picks["resorry"] = rng.random() < rate and bool(LATE_IN_ORIGINAL.search(first["original"]))
        picks["strong"] = rng.random() < rate and register != "hapsyo"
        picks["confirm"] = rng.random() < rate and is_ask and first["split"] in ADDED_SPLITS
        confirm_choice = rng.choice(CONFIRMED[register]) if register in CONFIRMED else None
        # judge-v7의 종류. 따로 만든 난수로 고른다(앞선 판의 결과가 그대로다)
        if register in RESORRIES:
            own = random.Random(f"{seed}:{group_id}:delaysorry")
            tails["delaysorry"] = (own.choice(RESORRIES[register]), HAS_RESORRY)
        picks["delaysorry"] = "delaysorry" in tails and delay_in_original(first["original"])
        picks = {kind: on and kind in kinds for kind, on in picks.items()}
        normal = next((m for m in members if not any(m["labels"].values())), None)
        if picks["added"] and added_choice:
            new_pair = (
                added_fact_pair(normal, added_choice, added_front, late_by_meaning=late_by_meaning)
                if normal
                else None
            )
            if new_pair:
                created.setdefault(normal["pair_id"], []).append(new_pair)
                counts["added"] += 1
        if picks["confirm"] and confirm_choice and normal:
            new_pair = added_fact_pair(normal, confirm_choice, False, tag="cf")
            if new_pair:
                created.setdefault(normal["pair_id"], []).append(new_pair)
                counts["confirm"] += 1
        for member in members:
            text, applied = member["rewritten"], []
            # 맺음 인사는 마지막에(앞의 둘이 그 안의 말을 건드리지 않게)
            order = ("promise", "strong", "feeling", "closer", "request", "recheck", "resorry", "delaysorry")
            for kind in order:
                if not picks[kind]:
                    continue
                if kind == "promise":
                    new = add_promise_emphasis(text)
                elif kind == "strong":
                    new = add_strong_emphasis(text)
                elif kind in tails:
                    sentence, already = tails[kind]
                    new = add_tail(text, sentence, already) if sentence else None
                elif kind == "feeling":
                    new = add_feeling_emphasis(text)
                elif kind == "request":
                    new = add_request_closer(text, request_closer) if request_closer else None
                else:
                    new = add_closer(text, closer) if closer else None
                if new is not None:
                    text = new
                    applied.append(kind)
                    counts[kind] += 1
            if applied:
                changed[member["pair_id"]] = {
                    **member,
                    "rewritten": text,
                    "meta": {
                        **member["meta"],
                        "politeness_aug": [*member["meta"].get("politeness_aug", []), *applied],
                    },
                }
    out: list[dict[str, Any]] = []
    for row in rows:
        out.append(changed.get(row["pair_id"], row))
        if row["pair_id"] in created:  # 새 위반 쌍은 보강하기 전의 정상 쌍에서 만든다
            out.extend(created[row["pair_id"]])
    return out, counts


def main(argv: Sequence[str] | None = None) -> int:
    use_utf8_output()
    p = argparse.ArgumentParser(description="고친 문장에 맺음 인사·강조 부사를 붙여 판정 데이터를 보강한다")
    p.add_argument("--data", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--rate", type=float, default=0.3, help="종류마다 붙일 초안의 비율 (기본 0.3)")
    p.add_argument("--seed", type=int, default=SEED)
    p.add_argument(
        "--kinds",
        default=",".join(DEFAULT_KINDS),
        help=f"쉼표로 나눈 종류 ({', '.join(KINDS)}). request: 부탁에 조건부 맺음말 · "
        "added: 정상 쌍에 사정·약속을 덧붙여 위반 쌍을 새로 만든다(학습·검증 묶음만) · "
        "recheck: 물음 뒤에 '시간 돼?' · resorry: 원문에 있는 늦음을 다시 사과 · strong: 약속 앞에 "
        "'무조건' · confirm: 물음을 확정된 약속으로 바꾼 위반 쌍을 새로 만든다(학습·검증 묶음만) · "
        "delaysorry: 글자 없이 뜻으로 늦음을 말한 원문에 늦음 사과(정상, 맞는 초안 전부)",
    )
    p.add_argument(
        "--late-by-meaning",
        action="store_true",
        help="added의 늦음·기다림 문장을 원문이 늦음일 수도 있는 말을 하는 초안에는 붙이지 않는다 (judge-v7)",
    )
    p.add_argument("--eval-cases", type=Path, default=None)
    p.add_argument("--no-eval-check", action="store_true")
    p.add_argument("--overwrite", action="store_true")
    args = p.parse_args(argv)
    if not 0 <= args.rate <= 1:
        print("--rate는 0 이상 1 이하입니다", file=sys.stderr)
        return 2
    kinds = [k.strip() for k in args.kinds.split(",") if k.strip()]
    if not kinds or set(kinds) - set(KINDS):
        print(f"--kinds는 {KINDS} 가운데서 고릅니다", file=sys.stderr)
        return 2
    if args.out.exists() and not args.overwrite:
        print(f"이미 있습니다: {args.out} (덮어쓰려면 --overwrite)", file=sys.stderr)
        return 2
    originals = None
    if not args.no_eval_check:
        eval_cases = args.eval_cases or DEFAULT_EVAL_CASES
        if not eval_cases.is_file():
            print(
                f"평가 사례 파일이 없습니다: {eval_cases} (--eval-cases 또는 --no-eval-check)",
                file=sys.stderr,
            )
            return 2
        originals = load_eval_originals(eval_cases)

    report = Report()
    rows = read_jsonl(args.data, report)
    if report.errors:
        print(format_report(report), file=sys.stderr)
        return 1
    out_rows, counts = augment(
        rows, rate=args.rate, seed=args.seed, kinds=kinds, late_by_meaning=args.late_by_meaning
    )
    check = validate_rows(out_rows, eval_originals=originals)
    print(format_report(check))
    if not check.ok:
        print("보강한 결과가 검사를 통과하지 못해 쓰지 않았습니다.", file=sys.stderr)
        return 1

    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", encoding="utf-8", newline="\n") as f:
        f.writelines(json.dumps(row, ensure_ascii=False) + "\n" for row in out_rows)
    before = {r["pair_id"]: r for r in rows}
    pairs = [(before[b["pair_id"]], b) for b in out_rows if b["pair_id"] in before]
    pairs = [(a, b) for a, b in pairs if a["rewritten"] != b["rewritten"]]
    meta = {
        "created": datetime.now(UTC).isoformat(timespec="seconds"),
        "sha256": sha256_of(args.out),
        "input": {"file": args.data.as_posix(), "sha256": sha256_of(args.data)},
        "rate": args.rate,
        "seed": args.seed,
        "kinds": kinds,
        "late_by_meaning": args.late_by_meaning,
        "pairs_created": len(out_rows) - len(rows),
        "pairs_changed": len(pairs),
        "pairs_changed_by_kind": dict(sorted(counts.items())),
        "pairs_changed_by_class": dict(
            Counter("violation" if any(a["labels"].values()) else "normal" for a, _ in pairs)
        ),
    }
    args.out.with_name(args.out.name + ".meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"바뀐 쌍 {meta['pairs_changed']} · 종류별 {meta['pairs_changed_by_kind']}")
    print(f"정상·위반별 {meta['pairs_changed_by_class']}")
    print(f"썼습니다: {args.out} ({len(out_rows)}줄)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
