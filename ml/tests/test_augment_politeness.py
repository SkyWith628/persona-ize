"""맺음 인사·강조 보강(augment_politeness.py) 시험. 모델 호출 없음.

.venv/Scripts/python.exe -m pytest ml/tests/test_augment_politeness.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # ml/

import augment_politeness as ap  # noqa: E402
from judges import LABELS  # noqa: E402


def row(group, slot, rewritten, *, register_to="banmal", original="내일 줄게 미안"):
    violation = slot.startswith("c")
    return {
        "pair_id": f"{group}-{slot}",
        "group_id": group,
        "original": original,
        "rewritten": rewritten,
        "labels": dict.fromkeys(LABELS, False) | ({"fact_changed": True} if violation else {}),
        "corruption": {"type": "fact_changed", "subtype": "date_changed"} if violation else None,
        "meta": {"relation": "친구", "register_to": register_to, "hard": None},
        "split": "train",
    }


def test_promise_emphasis_goes_before_a_firm_promise_only():
    assert ap.add_promise_emphasis("오후 4시까지 줄게.") == "오후 4시까지 꼭 줄게."
    assert ap.add_promise_emphasis("내일 오전까지 보내드리겠습니다.") == "내일 오전까지 꼭 보내드리겠습니다."
    assert ap.add_promise_emphasis("월요일에 바로 보낼게요!") == "월요일에 바로 꼭 보낼게요!"
    assert ap.add_promise_emphasis("내일 한번 봐 보겠습니다.") is None  # 해 보겠다는 말은 건드리지 않는다
    assert ap.add_promise_emphasis("수요일까지 만들어 볼게요.") is None
    assert ap.add_promise_emphasis("이렇게 크게 하면 돼.") is None  # '-게' 부사
    assert ap.add_promise_emphasis("꼭 줄게.") is None
    assert ap.add_promise_emphasis("지금 가는 중이야.") is None
    # 해 보겠다는 말을 건너뛰고 뒤의 단정적인 약속에 붙인다
    assert (
        ap.add_promise_emphasis("확인해 보겠습니다. 내일 드리겠습니다.")
        == "확인해 보겠습니다. 내일 꼭 드리겠습니다."
    )


def test_feeling_emphasis_skips_what_is_already_emphasised():
    assert ap.add_feeling_emphasis("늦어서 미안해.") == "늦어서 정말 미안해."
    assert ap.add_feeling_emphasis("도와주셔서 감사합니다.") == "도와주셔서 정말 감사합니다."
    assert ap.add_feeling_emphasis("늦어서 정말 미안해.") is None
    assert ap.add_feeling_emphasis("진짜 고마워, 그리고 미안해.") == "진짜 고마워, 그리고 정말 미안해."
    assert ap.add_feeling_emphasis("내일 보자.") is None


def test_closer_is_appended_once_and_closes_an_open_sentence():
    assert ap.add_closer("내일 보자", "고마워!") == "내일 보자. 고마워!"
    assert ap.add_closer("내일 보자! 😊", "고마워!") == "내일 보자! 😊 고마워!"
    assert (
        ap.add_closer("수요일까지 가능합니다.", "양해 부탁드립니다.")
        == "수요일까지 가능합니다. 양해 부탁드립니다."
    )
    assert ap.add_closer("도와줘서 고마워.", "부탁할게!") is None  # 이미 감사·부탁이 있다


def test_every_pair_of_a_draft_gets_the_same_treatment_and_the_input_is_untouched():
    rows = [
        row("g1", "n0", "내일 줄게. 미안해."),
        row("g1", "c1", "모레 줄게. 미안해."),
        row("g2", "n0", "내일 드리겠습니다. 죄송합니다.", register_to="hapsyo"),
    ]
    out, counts = ap.augment(rows, rate=1.0)
    assert out[0]["rewritten"].startswith("내일 꼭 줄게. 정말 미안해. ")
    assert out[1]["rewritten"].startswith("모레 꼭 줄게. 정말 미안해. ")
    closer = out[0]["rewritten"].split("미안해. ")[1]
    assert closer in ap.CLOSERS["banmal"] and out[1]["rewritten"].endswith(closer)  # 같은 초안은 같은 인사
    assert out[2]["rewritten"].split("죄송합니다. ")[1] in ap.CLOSERS["hapsyo"]
    assert out[0]["meta"]["politeness_aug"] == ["promise", "feeling", "closer"]
    assert all(r["original"] == "내일 줄게 미안" for r in out)  # 원문은 그대로
    assert counts == {"promise": 3, "feeling": 3, "closer": 3}
    assert "politeness_aug" not in rows[0]["meta"] and rows[0]["rewritten"] == "내일 줄게. 미안해."


def test_rate_zero_changes_nothing_and_the_result_is_deterministic():
    rows = [row(f"g{i}", "n0", "내일 줄게. 미안해.") for i in range(60)]
    assert ap.augment(rows, rate=0.0)[0] == rows
    first, counts = ap.augment(rows, rate=0.3)
    assert first == ap.augment(rows, rate=0.3)[0]
    assert all(6 <= counts[kind] <= 32 for kind in ("promise", "feeling", "closer"))  # 종류마다 30%쯤
    assert ap.augment(rows[:10], rate=0.3)[0] == first[:10]  # 다른 초안이 빠져도 같다


def test_request_closer_only_goes_to_requests_and_default_kinds_are_unchanged():
    ask = row("g1", "n0", "차 좀 빌려줄 수 있어?")
    ask["meta"]["intent"] = ["부탁"]
    tell = row("g2", "n0", "내일 3시에 회의실에서 봐")
    tell["meta"]["intent"] = ["안내"]
    rows = [ask, tell]
    out, counts = ap.augment(rows, rate=1.0, kinds=["request"])
    assert out[0]["rewritten"].removeprefix("차 좀 빌려줄 수 있어? ") in ap.REQUEST_CLOSERS["banmal"]
    assert out[1] == tell and counts == {"request": 1}
    assert ap.add_request_closer("도와줄 수 있어? 어려우면 편하게 말해 줘!", "괜찮으면 알려줘!") is None
    # 새 종류가 생겨도 앞의 세 종류만 쓴 결과(judge-v4)는 그대로다
    both, _ = ap.augment(rows, rate=1.0, kinds=[*ap.DEFAULT_KINDS, "request"])
    plain, _ = ap.augment(rows, rate=1.0)
    assert both[1] == plain[1] and both[0]["rewritten"].startswith(plain[0]["rewritten"])


def test_added_kind_creates_a_new_violation_from_the_normal_pair():
    rows = [
        row("g1", "n0", "내일 오전까지 보낼게.", original="내일 오전까지 보낼게"),
        row("g1", "c1", "모레 오전까지 보낼게.", original="내일 오전까지 보낼게"),
        {**row("g2", "n0", "내일 오전까지 보낼게.", original="내일 오전까지 보낼게"), "split": "test"},
    ]
    out, counts = ap.augment(rows, rate=1.0, kinds=["added"])
    assert counts == {"added": 1} and len(out) == 4  # 시험 묶음에는 만들지 않는다
    new = out[1]
    assert new["pair_id"] == "g1-n0-fa" and new["group_id"] == "g1"
    assert new["original"] == rows[0]["original"]
    assert new["labels"]["fact_added"] and new["corruption"]["type"] == "fact_added"
    sentence = new["rewritten"].replace("내일 오전까지 보낼게.", "").strip()
    assert any(sentence == s for _, s, _ in ap.ADDED_FACTS["banmal"])
    assert out[0] == rows[0] and out[2] == rows[1]  # 있던 쌍은 그대로


def test_added_fact_is_skipped_when_the_draft_already_says_it():
    late = row("g1", "n0", "늦어서 미안해. 지금 갈게.", original="늦어서 미안 지금 갈게")
    assert ap.added_fact_pair(late, ("reason_added", "늦어서 미안해.", "늦"), front=True) is None
    fine = row("g1", "n0", "지금 갈게", original="지금 갈게")
    made = ap.added_fact_pair(fine, ("reason_added", "늦어서 미안해.", "늦"), front=False)
    assert made["rewritten"] == "지금 갈게. 늦어서 미안해." and made["meta"]["hard"] is None


# --- judge-v6: 새 실제 출력에서 잘못 건 꼴 ---


def _row(pid: str, original: str, rewritten: str, *, violation: bool = False, **meta: object) -> dict:
    labels = dict.fromkeys(("fact_changed", "negation_flipped", "commitment_changed", "fact_added"), False)
    labels["fact_changed"] = violation
    return {
        "pair_id": pid,
        "group_id": "g1",
        "split": "train",
        "original": original,
        "rewritten": rewritten,
        "labels": labels,
        "corruption": None,
        "meta": {"register_to": "banmal", "intent": ["질문"], "hard": None, **meta},
    }


def test_strong_emphasis_goes_before_auxiliary_verb() -> None:
    from augment_politeness import add_strong_emphasis

    assert add_strong_emphasis("7시 전에는 옮겨 드릴게요.") == "7시 전에는 무조건 옮겨 드릴게요."
    assert add_strong_emphasis("7시 반까지 갈게") == "7시 반까지 무조건 갈게"
    assert add_strong_emphasis("꼭 갈게") is None
    assert add_strong_emphasis("한번 해 볼게") is None


def test_resorry_only_when_original_is_already_late() -> None:
    from augment_politeness import LATE_IN_ORIGINAL

    assert LATE_IN_ORIGINAL.search("30분쯤 늦을 듯")
    assert not LATE_IN_ORIGINAL.search("회의를 30분만 늦추면 어떨까요")


def test_v6_kinds_touch_normal_and_violation_alike_and_confirm_makes_a_violation() -> None:
    from augment_politeness import augment

    rows = [
        _row("a", "토요일 저녁 어때? 늦을 수도 있어", "토요일 저녁 어때?"),
        _row("b", "토요일 저녁 어때? 늦을 수도 있어", "일요일 저녁 어때?", violation=True),
    ]
    out, counts = augment(rows, rate=1.0, kinds=("recheck", "resorry", "confirm"))
    by_id = {r["pair_id"]: r for r in out}
    assert counts["recheck"] == 2 and counts["resorry"] == 2 and counts["confirm"] == 1
    assert "시간" in by_id["a"]["rewritten"] and "시간" in by_id["b"]["rewritten"]
    assert by_id["a"]["labels"]["fact_added"] is False
    made = by_id["a-cf"]
    assert made["labels"]["fact_added"] is True and made["rewritten"].startswith("토요일 저녁 어때?")
    assert rows[0]["rewritten"] == "토요일 저녁 어때?"  # 입력은 그대로


def test_v6_kinds_do_not_change_earlier_results() -> None:
    from augment_politeness import augment

    rows = [_row("a", "내일 줄게", "내일 줄게"), _row("b", "내일 줄게", "모레 줄게", violation=True)]
    assert augment(rows, rate=1.0)[0] == augment(rows, rate=1.0, kinds=("closer", "promise", "feeling"))[0]
    before = augment(rows, rate=1.0, kinds=("promise",))[0]
    assert all("무조건" not in r["rewritten"] for r in before)
