"""이름이 든 호칭 보강(augment_address.py) 시험. 모델 호출 없음.

.venv/Scripts/python.exe -m pytest ml/tests/test_augment_address.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # ml/

import augment_address as aa  # noqa: E402
from judges import LABELS  # noqa: E402


def row(
    group, slot, rewritten, *, relation="팀장", register_to="hapsyo", split="train", original="내일 보낼게"
):
    violation = slot.startswith("c")
    return {
        "pair_id": f"{group}-{slot}",
        "group_id": group,
        "original": original,
        "rewritten": rewritten,
        "labels": dict.fromkeys(LABELS, False) | ({"fact_changed": True} if violation else {}),
        "corruption": {"type": "fact_changed", "subtype": "date_changed"} if violation else None,
        "meta": {"relation": relation, "register_to": register_to, "hard": None},
        "split": split,
    }


def test_address_forms_follow_relation_and_register():
    assert aa.make_address("팀장", "hapsyo", "민석") == ("민석 팀장님", "팀장님")
    assert aa.make_address("친구", "banmal", "민석") == ("민석아", None)  # 받침이 있으면 아
    assert aa.make_address("친구", "banmal", "수아") == ("수아야", None)
    assert aa.make_address("동료", "haeyo", "수아") == ("수아 씨", None)
    assert aa.make_address("부모", "haeyo", "수아") is None  # 엄마·이모에는 이름을 붙이지 않는다


def test_existing_title_is_replaced_once_and_missing_one_is_prepended():
    assert aa.apply_address("팀장님, 내일 보내겠습니다.", "민석 팀장님", "팀장님", comma=True) == (
        "민석 팀장님, 내일 보내겠습니다."
    )
    assert aa.apply_address("내일 보내겠습니다.", "민석 팀장님", "팀장님", comma=True) == (
        "민석 팀장님, 내일 보내겠습니다."
    )
    assert aa.apply_address("내일 보낼게", "수아야", None, comma=False) == "수아야 내일 보낼게"


def test_every_pair_of_a_chosen_draft_gets_the_same_address_and_the_draft_is_untouched():
    rows = [
        row("g1", "n0", "팀장님, 내일 보내겠습니다."),
        row("g1", "c1", "팀장님, 모레 보내겠습니다."),
        row("g2", "n0", "엄마, 내일 보낼게요.", relation="부모", register_to="haeyo"),
    ]
    out, counts = aa.augment(rows, rate=1.0)
    g1 = [r for r in out if r["group_id"] == "g1"]
    address = g1[0]["meta"]["address_aug"]
    assert address.endswith(" 팀장님") and address.split()[0] in aa.TRAIN_NAMES
    assert all(r["rewritten"].startswith(address) and r["meta"]["address_aug"] == address for r in g1)
    assert all(r["original"] == "내일 보낼게" for r in out)  # 원문은 그대로
    assert out[2] == rows[2] and counts == {"train": 1}  # 가족 호칭은 건드리지 않는다
    assert "address_aug" not in rows[0]["meta"]  # 입력을 고치지 않는다


def test_rate_zero_changes_nothing_and_the_result_is_deterministic():
    rows = [row(f"g{i}", "n0", "내일 보내겠습니다.") for i in range(40)]
    assert aa.augment(rows, rate=0.0)[0] == rows
    first, counts = aa.augment(rows, rate=0.5)
    assert first == aa.augment(rows, rate=0.5)[0]
    assert 8 <= counts["train"] <= 32  # 절반쯤
    # 다른 초안이 빠져도 남은 초안의 결과는 같다
    assert aa.augment(rows[:10], rate=0.5)[0] == first[:10]


def test_names_are_split_by_pool_and_never_collide_with_names_in_the_text():
    assert not set(aa.TRAIN_NAMES) & set(aa.EVAL_NAMES)
    assert not {"지현", "준호", "유진", "서연"} & (set(aa.TRAIN_NAMES) | set(aa.EVAL_NAMES))
    train = [row(f"g{i}", "n0", "내일 보낼게", relation="친구", register_to="banmal") for i in range(30)]
    test = [{**r, "split": "test"} for r in train]
    used_train = {r["meta"]["address_aug"][:2] for r in aa.augment(train, rate=1.0)[0]}
    used_test = {r["meta"]["address_aug"][:2] for r in aa.augment(test, rate=1.0)[0]}
    assert used_train <= set(aa.TRAIN_NAMES) and used_test <= set(aa.EVAL_NAMES)

    crowded = "".join(n for n in aa.TRAIN_NAMES if n != "수아")  # 수아만 글에 없다
    only = [
        row(f"h{i}", "n0", "내일 보낼게", relation="친구", register_to="banmal", original=crowded)
        for i in range(5)
    ]
    assert {r["meta"]["address_aug"] for r in aa.augment(only, rate=1.0)[0]} == {"수아야"}
