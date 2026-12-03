"""비교 실험 틀(run_experiments.py · collect_results.py) 시험. torch·matplotlib 없이 돈다.

.venv/Scripts/python.exe -m pytest ml/tests/test_experiments.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # ml/

import collect_results as cr  # noqa: E402
import export_judge as ej  # noqa: E402
import run_experiments as rx  # noqa: E402
import train as tr  # noqa: E402
from judges import LABELS  # noqa: E402

ML = Path(__file__).resolve().parents[1]


def write(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


def seed_report(recall: float, fpr: float, curve: bool = True) -> dict:
    labels = {name: {"recall": recall} for name in LABELS}
    report = {
        "threshold": 0.9,
        "test": {
            "violation_recall": recall,
            "false_positive_rate": fpr,
            "auroc": 0.99,
            "labels": labels,
            "violations": 100,
            "normals": 200,
        },
        "test_rule_passed": {"violation_recall": recall - 0.1, "false_positive_rate": fpr},
    }
    if curve:
        report["test_curve"] = [[0.0, 0.0], [1.0, 1.0]]
    return report


def make_run(runs: Path, name: str, seeds: dict[str, tuple[float, float]], *, params=None, real=True) -> None:
    write(
        runs / name / "eval.json",
        {
            "data": {"file": "artifacts/data/judge-v3/x.jsonl"},
            "seeds": {s: seed_report(*v) for s, v in seeds.items()},
        },
    )
    for seed in seeds:
        result = {
            "status": "done",
            "seed": int(seed),
            "hyperparameters": {
                "base": "artifacts/runs/intermediate-v1/skt__A.X-Encoder-base/model",
                "lr": 2e-5,
                "epochs": 5,
            },
            "rows": {"train": 100},
            "epochs": [{}, {}],
            "best": {"epoch": 1, "val_loss": 0.02},
            "minutes": 1.5,
            "peak_gb": 5.0,
            "data": {"file": "artifacts/data/judge-v3/x.jsonl"},
        }
        if params:
            result["params"] = params
        write(runs / name / f"seed{seed}" / "result.json", result)
    if real:
        per_seed = {s: {"violation_recall": 0.5, "false_positive_rate": 0.1} for s in seeds}
        write(runs / name / "scored-sheet.json", {"against_labels": {"per_seed": per_seed}})


GRID = {
    "name": "g",
    "reference": "ref",
    "real": {"csv": "step0/sheet.csv", "labels": "x.jsonl"},
    "experiments": [
        {"name": "ref", "kind": "existing", "axes": ["method", "loss"], "label": "기준"},
        {"name": "lora", "axes": ["method"], "label": "LoRA", "overrides": {"method": "lora"}},
        {"name": "later", "axes": ["loss"], "label": "아직"},
    ],
}


def test_shipped_grid_is_valid_and_every_experiment_builds_a_valid_training_config():
    grid = rx.load_grid(ML / "configs" / "experiments-v1.json")
    base = json.loads((ML / grid["base_config"]).read_text(encoding="utf-8"))
    for exp in grid["experiments"]:
        if exp.get("kind", "train") != "train":
            continue
        cfg = {**tr.DEFAULTS, **rx.experiment_config(base, exp)}
        assert tr.validate_config(cfg)["run_name"] == exp["name"]
        assert set(exp["overrides"]) <= set(tr.DEFAULTS)  # 모르는 항목을 얹지 않는다


@pytest.mark.parametrize(
    "broken",
    [
        {"name": "a", "kind": "nope", "axes": ["x"]},
        {"name": "a", "kind": "rule", "axes": ["x"]},  # data 없음
        {"name": "a", "kind": "existing", "axes": ["x"], "overrides": {"lr": 1}},
        {"name": "a", "axes": []},
        {"name": "a", "kind": "soup", "axes": ["x"]},  # from 없음
    ],
)
def test_load_grid_rejects_a_broken_experiment(tmp_path, broken):
    write(tmp_path / "grid.json", {"name": "g", "reference": "a", "experiments": [broken]})
    with pytest.raises(SystemExit):
        rx.load_grid(tmp_path / "grid.json")


def test_experiment_config_changes_only_the_overrides():
    base = {"_comment": "x", "lr": 2e-5, "epochs": 5, "run_name": "base"}
    cfg = rx.experiment_config(base, {"name": "e1", "overrides": {"lr": 1e-3}})
    assert cfg == {"lr": 1e-3, "epochs": 5, "run_name": "e1"}
    assert rx.digest_of(cfg) != rx.digest_of({**cfg, "lr": 2e-5})  # 설정이 바뀌면 다시 돌린다


def test_is_done_needs_the_same_config_the_curve_and_the_real_scores(tmp_path):
    make_run(tmp_path, "e", {"42": (0.9, 0.01)})
    run = tmp_path / "e"
    assert not rx.is_done(run, "abc", "step0/sheet.csv", "train")  # 표식 없음
    write(run / "experiment.json", {"digest": "abc"})
    assert rx.is_done(run, "abc", "step0/sheet.csv", "train")
    assert not rx.is_done(run, "other", "step0/sheet.csv", "train")
    assert not rx.is_done(run, "abc", "step0/other.csv", "train")  # 그 CSV의 채점이 없다
    assert rx.is_done(run, "abc", "step0/other.csv", "rule")  # 규칙 판정기는 실제 출력 채점을 하지 않는다
    make_run(tmp_path, "old", {"42": (0.9, 0.01)})
    write(tmp_path / "old" / "eval.json", {"seeds": {"42": seed_report(0.9, 0.01, curve=False)}})
    write(tmp_path / "old" / "experiment.json", {"digest": "abc"})
    assert not rx.is_done(tmp_path / "old", "abc", None, "existing")  # 곡선 없는 예전 평가


def test_collect_reads_seeds_and_reports_what_is_missing(tmp_path):
    make_run(tmp_path, "ref", {"42": (0.98, 0.01), "43": (1.0, 0.03)})
    make_run(tmp_path, "lora", {"42": (0.9, 0.02)}, params={"total": 1000, "trainable": 10})
    rows, missing = cr.collect(GRID, tmp_path)
    assert missing == ["later"] and len(rows) == 3
    ref = rows[0]
    assert (
        ref["reference"]
        and ref["base"] == "A.X-Encoder-base (중간 학습)"
        and ref["data_version"] == "judge-v3"
    )
    assert (ref["recall"], ref["rp_recall"], ref["real_recall"], ref["epochs_run"]) == (0.98, 0.88, 0.5, 2)
    assert (ref["params_total"], ref["params_trainable"]) == (
        1000,
        1000,
    )  # 전체 미세조정: 같은 바탕의 전체 수

    summary = {s["name"]: s for s in cr.summarize(rows)}
    assert summary["ref"]["seeds"] == 2 and summary["ref"]["recall"] == pytest.approx(0.99)
    assert summary["ref"]["recall_std"] == pytest.approx(0.01414, abs=1e-4)
    assert summary["lora"]["recall_std"] is None and summary["lora"]["params_trainable"] == 10

    text = cr.markdown(GRID, list(summary.values()), missing)
    assert "## 미세조정 기법" in text and "★ 기준" in text and "later" in text
    assert text.count("★ 기준") == 2  # 기준 실험은 자기가 속한 축마다 나온다


def test_short_base_names():
    assert cr.short_base("skt/A.X-Encoder-base") == "A.X-Encoder-base"
    assert cr.short_base("artifacts/runs/intermediate-v1/beomi__KcELECTRA-base--v2022/model") == (
        "KcELECTRA-base (중간 학습)"
    )
    assert cr.short_base(None) == ""


def test_export_picks_the_seed_by_validation_loss_and_carries_the_threshold():
    results = {
        "42": {"best": {"val_loss": 0.03}},
        "43": {"best": {"val_loss": 0.02}},
        "44": {"best": {"val_loss": 0.02}},
    }
    assert ej.pick_seed(results) == "43"  # 가장 낮은 검증 손실, 같으면 작은 번호
    base = {"version": "judge:x", "max_len": 256, "labels": list(LABELS), "data_sha256": "abc"}
    info = ej.judge_info(base, seed_report(0.99, 0.01), "exp", "43", 0.01)
    assert info["threshold"] == 0.9 and info["source"] == {"run": "exp", "seed": 43}
    assert info["version"] == "judge:x" and info["labels"] == list(LABELS)  # 학습이 쓴 값은 그대로


def test_soup_result_points_at_its_ingredients_and_refuses_mixed_data():
    import soup

    def seed(n, sha="abc"):
        return {
            "seed": n,
            "version": f"judge:base:judge-v5:seed{n}",
            "hyperparameters": {"lr": 2e-5},
            "data": {"file": "d.jsonl", "sha256": sha},
            "rows": {"train": 10},
            "minutes": 1.5,
        }

    result = soup.soup_result([seed(42), seed(43)], "judge-v5", "exp-soup")
    assert result["version"] == "judge:base:judge-v5:soup2" and result["seed"] == 0
    assert result["soup"] == {"from_run": "judge-v5", "seeds": [42, 43]}
    assert result["model_dir"] == "artifacts/runs/exp-soup/seed0/model" and result["minutes"] == 3.0
    with pytest.raises(ValueError, match="데이터"):
        soup.soup_result([seed(42), seed(43, sha="other")], "judge-v5", "exp-soup")
