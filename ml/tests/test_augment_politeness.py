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
