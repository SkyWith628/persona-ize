"""학습 방법·데이터 양 선택지와 평가 곡선 시험. torch 없이 돈다.

.venv/Scripts/python.exe -m pytest ml/tests/test_train_methods.py
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # ml/

import evaluate as ev  # noqa: E402
import train as tr  # noqa: E402

BASE = ["--base", "b", "--data", "d.jsonl", "--run-name", "r"]


def rows(groups: int, per_group: int = 3) -> list[dict]:
    return [{"pair_id": f"g{g}-{i}", "group_id": f"g{g}"} for g in range(groups) for i in range(per_group)]


def test_defaults_keep_the_old_behaviour():
    cfg = tr.build_config(BASE)
    assert (cfg["method"], cfg["loss"], cfg["train_fraction"], cfg["layer_decay"]) == (
        "full",
        "bce",
        1.0,
        1.0,
    )


@pytest.mark.parametrize(
    "extra",
    [
        ["--train-fraction", "0"],
        ["--train-fraction", "1.5"],
        ["--layer-decay", "0"],
        ["--layer-decay", "0.8", "--method", "lora"],  # 층별 학습률은 전체 미세조정에서만
        ["--lora-r", "0"],
        ["--focal-gamma", "-1"],
        ["--label-smoothing", "0.5"],
        ["--label-smoothing", "-0.1"],
    ],
)
def test_config_rejects_bad_method_settings(extra):
    with pytest.raises(SystemExit):
        tr.build_config([*BASE, *extra])


def test_take_fraction_keeps_whole_drafts_and_nests():
    data = rows(40)
    assert tr.take_fraction(data, 1.0) == data
    quarter, half = tr.take_fraction(data, 0.25), tr.take_fraction(data, 0.5)
    assert len({r["group_id"] for r in quarter}) == 10 and len(quarter) == 30  # 초안 단위로 통째로
    assert {r["pair_id"] for r in quarter} < {r["pair_id"] for r in half}  # 큰 비율이 작은 비율을 품는다
    assert tr.take_fraction(data, 0.25) == quarter  # 시드 없이 같은 결과
    assert len({r["group_id"] for r in tr.take_fraction(data, 0.001)}) == 1  # 하나는 남긴다


def test_layer_lrs_shrink_towards_the_embeddings():
    names = [
        "bert.embeddings.word_embeddings.weight",
        "bert.encoder.layer.0.attention.self.query.weight",
        "bert.encoder.layer.1.output.dense.weight",
        "classifier.weight",
    ]
    lrs = tr.layer_lrs(names, 1.0, 0.5)
    assert [lrs[n] for n in names] == [0.125, 0.25, 0.5, 1.0]
    modern = tr.layer_lrs(
        ["model.layers.0.attn.Wqkv.weight", "model.layers.11.mlp.Wi.weight", "head.w"], 1.0, 0.5
    )
    assert modern["head.w"] == 1.0 and modern["model.layers.11.mlp.Wi.weight"] == 0.5
    assert all(v == 2e-5 for v in tr.layer_lrs(names, 2e-5, 1.0).values())


def test_roc_points_follow_the_same_rule_as_the_threshold():
    normal, violation = [0.1, 0.2, 0.6], [0.5, 0.9, 0.9]
    points = ev.roc_points(normal, violation)
    assert points[0] == (0.0, 0.0) and points[-1] == (1.0, 1.0)
    assert (0.0, 2 / 3) in points  # 0.9 둘은 한 번에 넘어간다
    assert (1 / 3, 2 / 3) in points and (1 / 3, 1.0) in points
    assert ev.auroc(points) == pytest.approx(8 / 9, abs=1e-4)  # 정상 0.6이 위반 0.5보다 높은 한 쌍만 틀림
    assert ev.roc_points([], violation) == [] and ev.auroc([]) is None


def test_perfect_and_thinned_curves():
    assert ev.auroc(ev.roc_points([0.1, 0.2], [0.8, 0.9])) == 1.0
    many = [(i / 1000, i / 1000) for i in range(1001)]
    thinned = ev.thin(many, limit=50)
    assert len(thinned) == 50 and thinned[0] == [0.0, 0.0] and thinned[-1] == [1.0, 1.0]
    assert ev.thin(many[:10]) == [[round(x, 5), round(y, 5)] for x, y in many[:10]]


def test_label_smoothing_is_off_by_default_and_softens_both_ends():
    assert tr.build_config(BASE)["label_smoothing"] == 0.0
    assert tr.build_config([*BASE, "--label-smoothing", "0.1"])["label_smoothing"] == 0.1
    assert tr.smooth_target(1.0, 0.1) == pytest.approx(0.95) and tr.smooth_target(0.0, 0.1) == pytest.approx(
        0.05
    )
    assert tr.smooth_target(1.0, 0.0) == 1.0 and tr.smooth_target(0.0, 0.0) == 0.0


def test_middle_share_and_calibration_error():
    assert ev.middle_share([0.0, 0.01, 0.5, 0.99, 1.0]) == 0.2
    assert ev.middle_share([]) is None

    def pair(on):
        return {"labels": {name: on for name in ev.LABELS}}

    def scores(value):
        return dict.fromkeys(ev.LABELS, value)

    # 늘 0.9라고 말하는데 절반만 맞으면 오차 0.4
    assert ev.calibration_error([pair(True), pair(False)], [scores(0.9), scores(0.9)]) == pytest.approx(0.4)
    # 1.0과 0.0으로 말하고 다 맞으면 0
    assert ev.calibration_error([pair(True), pair(False)], [scores(1.0), scores(0.0)]) == 0.0
    assert ev.calibration_error([], []) is None
