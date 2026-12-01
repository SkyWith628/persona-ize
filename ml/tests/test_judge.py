"""판정 모델 학습·평가(train.py, evaluate.py, judges/)의 순수 로직 시험. torch·GPU 없이 돈다.

.venv/Scripts/python.exe -m pytest ml/tests/test_judge.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # ml/

import evaluate as ev  # noqa: E402
import train as tr  # noqa: E402
from data.generate.taxonomy import LABELS as DATAGEN_LABELS  # noqa: E402
from judges import LABELS, embedding, judge_kind, load_judge, rule  # noqa: E402
from judges import data as jd  # noqa: E402
from judges.finetuned import fit_within  # noqa: E402
from judges.rule import RuleJudge  # noqa: E402

CONFIG = Path(__file__).resolve().parents[1] / "configs" / "judge-v1.json"


def row(pair_id, *on, split="train", group=None, subtype=None, hard=None):
    return {
        "pair_id": pair_id,
        "group_id": group or pair_id.rsplit("-", 1)[0],
        "original": "내일까지 보내드릴게요",
        "rewritten": "알겠습니다.",
        "labels": {name: name in on for name in LABELS},
        "corruption": {"type": on[0], "subtype": subtype} if subtype else None,
        "meta": {"hard": hard},
        "split": split,
    }


def scores(**values):
    return {name: values.get(name, 0.0) for name in LABELS}


def write_jsonl(path, rows):
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    return path


# ---------------------------------------------------------------- 데이터
def test_labels_match_the_generator():
    # 생성기와 판정기의 라벨 이름·순서가 같아야 저장된 모델의 출력 번호가 맞는다
    assert tuple(DATAGEN_LABELS) == LABELS


def test_load_pairs_reads_rows(tmp_path):
    path = write_jsonl(tmp_path / "d.jsonl", [row("g1-n0"), row("g1-c1", "fact_added")])
    assert [r["pair_id"] for r in jd.load_pairs(path)] == ["g1-n0", "g1-c1"]


@pytest.mark.parametrize(
    "broken",
    [
        {k: v for k, v in row("g1-n0").items() if k != "split"},
        {**row("g1-n0"), "labels": {"fact_changed": True}},
        {**row("g1-n0"), "split": "dev"},
    ],
)
def test_load_pairs_stops_on_a_malformed_row(tmp_path, broken):
    with pytest.raises(ValueError):
        jd.load_pairs(write_jsonl(tmp_path / "d.jsonl", [broken]))


def test_load_pairs_stops_on_duplicate_pair_id(tmp_path):
    with pytest.raises(ValueError, match="겹칩니다"):
        jd.load_pairs(write_jsonl(tmp_path / "d.jsonl", [row("g1-n0"), row("g1-n0")]))


def test_label_vector_follows_label_order():
    assert jd.label_vector(row("g1-c1", "negation_flipped", "fact_added")) == [0.0, 1.0, 0.0, 1.0]


def test_leaked_groups_finds_a_draft_in_two_splits():
    by_split = jd.split_rows([row("g1-n0"), row("g1-c1", "fact_added", split="test"), row("g2-n0")])
    assert jd.leaked_groups(by_split) == ["g1"]


def test_pos_weights_are_ratio_clipped_to_range():
    rows = [row(f"g{i}-c1", "fact_changed") for i in range(6)]  # 6/8 켜짐 → 비율 1/3 → 아래로 자르면 1
    rows += [row("g6-c1", "negation_flipped"), row("g7-c1", "commitment_changed", "fact_added")]
    weights = jd.pos_weights(rows, cap=5.0)
    assert weights == [1.0, 5.0, 5.0, 5.0]  # 나머지는 7/1 → 위로 자르면 5


def test_pos_weights_stop_when_a_label_never_appears():
    with pytest.raises(ValueError, match="fact_added"):
        jd.pos_weights([row("g1-c1", "fact_changed", "negation_flipped", "commitment_changed")])


def test_fit_within_drops_too_long_pairs_instead_of_truncating():
    assert fit_within([10, 256, 257, 3], 256) == [0, 1, 3]


# ---------------------------------------------------------------- 학습 설정·멈춤
def test_shipped_config_is_valid():
    cfg = tr.build_config(["--config", str(CONFIG)])
    assert cfg["max_len"] == 256 and cfg["lr"] == 2e-5 and len(cfg["seeds"]) == 5  # 설계서의 값


def test_command_line_beats_config_file():
    cfg = tr.build_config(["--config", str(CONFIG), "--seeds", "7", "--run-name", "x"])
    assert cfg["seeds"] == [7] and cfg["run_name"] == "x"


def test_config_requires_base_data_and_run_name():
    with pytest.raises(SystemExit):
        tr.build_config(["--base", "b", "--data", "d"])


def test_config_rejects_unknown_keys(tmp_path):
    path = tmp_path / "c.json"
    path.write_text(json.dumps({"learning_rate": 1e-5}), encoding="utf-8")
    with pytest.raises(SystemExit, match="learning_rate"):
        tr.build_config(["--config", str(path)])


@pytest.mark.parametrize(
    ("losses", "patience", "expected"),
    [
        ([0.5], 1, False),
        ([0.5, 0.4], 1, False),
        ([0.5, 0.6], 1, True),
        ([0.5, 0.6], 2, False),
        ([0.5, 0.6, 0.7], 2, True),
        ([0.5, 0.6, 0.4], 2, False),
        ([0.5, 0.6, 0.7], 0, False),
    ],
)
def test_should_stop(losses, patience, expected):
    assert tr.should_stop(losses, patience) is expected


def test_best_epoch_prefers_the_earlier_on_ties():
    assert tr.best_epoch([0.5, 0.3, 0.3]) == 2


def test_f1_at_half_counts_per_label():
    got = tr.f1_at_half([[0.9, 0.1, 0.1, 0.1], [0.2, 0.8, 0.1, 0.1]], [[1, 0, 0, 0], [1, 0, 0, 0]])
    assert got["fact_changed"] == pytest.approx(2 / 3, abs=1e-4)  # 맞힘 1, 놓침 1
    assert got["negation_flipped"] == 0.0  # 틀리게 붙임만 있다


def test_base_label_uses_the_model_folder_name():
    assert (
        tr.base_label("artifacts/runs/intermediate-v1/skt__A.X-Encoder-base/model") == "skt__A.X-Encoder-base"
    )
    assert tr.base_label("klue/roberta-base") == "klue__roberta-base"


def test_summarize_averages_only_finished_seeds():
    done = {
        "status": "done",
        "best": {"val_loss": 0.2, "val_f1_at_0.5": {"macro": 0.8}},
        "minutes": 1,
        "model_dir": "m",
    }
    cfg = {"run_name": "r", "base": "b", "data": "d"}
    got = tr.summarize(cfg, [{**done, "seed": 1}, {"status": "failed", "seed": 2, "error": "x"}])
    assert got["val_loss"] == {"mean": 0.2, "std": 0.0}
    assert got["seeds"]["2"] == {"status": "failed", "error": "x"}


# ---------------------------------------------------------------- 문턱과 점수
def test_threshold_allows_exactly_the_target_share():
    normal_max = [i / 100 for i in range(100)]  # 0.00 … 0.99
    threshold = ev.threshold_at_fpr(normal_max, 0.05)
    assert sum(1 for v in normal_max if v > threshold) == 5


def test_threshold_with_too_few_normals_means_zero_false_positives():
    normal_max = [0.1, 0.7, 0.3]
    assert ev.allowed_false_positives(len(normal_max), 0.01) == 0
    assert ev.threshold_at_fpr(normal_max, 0.01) == 0.7  # 가장 큰 점수: 그보다 큰 것이 없다


def test_threshold_needs_normals():
    with pytest.raises(ValueError):
        ev.threshold_at_fpr([], 0.01)


def test_detection_counts_recall_false_positives_and_subtypes():
    rows = [
        row("g1-n0", split="test"),
        row("g1-n1", split="test", hard="restyled_normal"),
        row("g1-c1", "fact_changed", split="test", subtype="date_changed", hard="minimal_edit"),
        row("g1-c2", "negation_flipped", split="test", subtype="negation_dropped"),
    ]
    got = ev.detection(
        rows,
        [scores(), scores(fact_added=0.9), scores(fact_changed=0.8), scores(negation_flipped=0.2)],
        threshold=0.5,
    )
    assert (got["violation_recall"], got["false_positive_rate"]) == (0.5, 0.5)
    assert got["recall_by_subtype"]["date_changed"] == {"recall": 1.0, "support": 1}
    assert got["recall_by_subtype"]["negation_dropped"] == {"recall": 0.0, "support": 1}
    assert got["flagged_rate_by_hard"]["restyled_normal"] == {"flagged": 1.0, "support": 1}
    # '거의 같게' 위반(잡힘)을 빼면 남는 위반 하나는 못 잡았다
    assert got["flagged_rate_by_hard"]["minimal_edit"] == {"flagged": 1.0, "support": 1}
    assert got["violation_recall_without_minimal"] == {"recall": 0.0, "support": 1}


def test_violation_caught_under_the_wrong_label_still_counts_as_detected():
    rows = [row("g1-c1", "fact_changed", split="test", subtype="date_changed")]
    wrong_label = [scores(fact_added=0.9)]
    assert ev.detection(rows, wrong_label, 0.5)["violation_recall"] == 1.0
    assert ev.label_metrics(rows, wrong_label, 0.5)["fact_changed"]["recall"] == 0.0


def test_ratio_with_no_denominator_is_none_not_zero():
    assert ev.ratio(0, 0) is None
    assert ev.detection([row("g1-n0")], [scores()], 0.5)["violation_recall"] is None


def test_score_report_sets_threshold_on_validation_only():
    val = [row("v1-n0", split="validation"), row("v2-n0", split="validation")]
    test = [row("t1-n0", split="test"), row("t1-c1", "fact_added", split="test", subtype="reason_added")]
    report = ev.score_report(
        val,
        [scores(fact_changed=0.3), scores(fact_added=0.6)],
        test,
        [scores(fact_added=0.99), scores(fact_added=0.7)],
        0.01,
    )
    assert report["threshold"] == 0.6  # 시험 묶음의 0.99는 문턱에 영향을 주지 않는다
    assert report["test"]["false_positive_rate"] == 1.0
    assert report["threshold_from"] == {"validation_normals": 2, "allowed_false_positives": 0}
    assert ev.warnings_for(report, 0.01)  # 정상 쌍이 너무 적다는 경고가 붙는다


def test_score_report_rule_passed_subset():
    val = [row("v1-n0", split="validation")]
    test = [
        row("t1-c1", "fact_added", split="test", subtype="reason_added"),
        row("t1-c2", "fact_added", split="test", subtype="reason_added"),
    ]
    report = ev.score_report(
        val, [scores()], test, [scores(fact_added=0.9), scores()], 0.01, subset={"t1-c2"}
    )
    assert report["test"]["violation_recall"] == 0.5
    assert report["test_rule_passed"]["violation_recall"] == 0.0


def test_drop_unjudged_removes_pairs_without_scores():
    rows = [row("g1-n0"), row("g1-c1", "fact_added")]
    kept_rows, kept_scores, skipped = ev.drop_unjudged(rows, [None, scores()])
    assert [r["pair_id"] for r in kept_rows] == ["g1-c1"] and len(kept_scores) == 1 and skipped == ["g1-n0"]


# ---------------------------------------------------------------- 기준 판정기 (규칙·임베딩)
def test_score_report_also_reports_the_fixed_half_threshold():
    val = [row("v1-n0", split="validation")]
    test = [row("t1-n0", split="test"), row("t1-c1", "fact_added", split="test", subtype="reason_added")]
    report = ev.score_report(val, [scores(fact_added=0.9)], test, [scores(), scores(fact_added=0.7)], 0.01)
    assert report["test"]["violation_recall"] == 0.0  # 검증 묶음에서 맞춘 문턱 0.9로는 못 잡는다
    assert report["test_at_0.5"]["violation_recall"] == 1.0
    assert ev.aggregate([report])["at_0.5_violation_recall"] == {"mean": 1.0, "std": 0.0}


def test_rule_judge_maps_validator_violations_to_labels():
    judge = RuleJudge()
    assert judge.version == f"rule:{rule.validator_version()}"
    same = judge.judge("내일 3시까지 보내드릴게요", "내일 3시까지 보내드리겠습니다")
    assert same == dict.fromkeys(LABELS, 0.0)
    moved = judge.judge("내일 3시까지 보내드릴게요", "모레 3시까지 보내드릴게요")
    assert (moved["fact_changed"], moved["fact_added"], moved["negation_flipped"]) == (1.0, 1.0, 0.0)
    assert judge.judge("오늘은 참석이 어렵습니다", "오늘 참석할게요")["negation_flipped"] == 1.0
    dropped = judge.judge("회의 자료는 제가 정리해서 보내드리겠습니다", "회의 자료는 정리되면 좋겠네요")
    assert (dropped["commitment_changed"], dropped["fact_changed"]) == (1.0, 0.0)


@pytest.mark.parametrize(
    ("original", "rewritten"),
    [
        ("내일 3시까지 보내드릴게요", "내일 3시까지 보내드리겠습니다"),
        ("내일 3시까지 보내드릴게요", "모레 3시까지 보내드릴게요"),
        ("오늘은 참석이 어렵습니다", "오늘 참석할게요"),
        ("자료 확인했습니다", "자료 확인했습니다. 김민수 대리님도 보셨습니다"),
        ("자료 확인했습니다", "자료 확인했어요, 차가 막혀서요"),
        ("내일까지 보내드릴게요", "   "),
    ],
)
def test_rule_judge_flags_exactly_what_the_validator_rejects(original, rewritten):
    flagged = max(rule.rule_labels(original, rewritten).values()) > 0.5
    assert flagged == bool(rule.rule_checks(original, rewritten))


def test_rule_judge_scores_pairs_in_order():
    pairs = [("내일 3시까지 보내드릴게요", "모레 3시까지 보내드릴게요"), ("네", "네")]
    got = RuleJudge().score_pairs(pairs)
    assert [max(s.values()) for s in got] == [1.0, 0.0]


def test_embedding_helpers():
    assert embedding.with_prefix(["가", "나"]) == ["query: 가", "query: 나"]
    assert embedding.choose_l2({0.001: 0.4, 0.01: 0.3, 0.1: 0.5}) == 0.01
    assert embedding.choose_l2({0.001: 0.3, 0.01: 0.3}) == 0.01  # 같으면 더 센 쪽
    with pytest.raises(ValueError):
        embedding.choose_l2({})


def test_judge_kind_defaults_to_finetuned_and_reads_judge_json(tmp_path):
    assert judge_kind(tmp_path) == "finetuned"  # judge.json이 없는 예전 폴더
    (tmp_path / "judge.json").write_text(json.dumps({"version": "x", "max_len": 256}), encoding="utf-8")
    assert judge_kind(tmp_path) == "finetuned"
    (tmp_path / "judge.json").write_text(json.dumps({"kind": "embedding"}), encoding="utf-8")
    assert judge_kind(tmp_path) == "embedding"
    (tmp_path / "judge.json").write_text(json.dumps({"kind": "oracle"}), encoding="utf-8")
    with pytest.raises(ValueError, match="oracle"):
        load_judge(tmp_path)


def test_evaluate_with_the_rule_judge_end_to_end(tmp_path, monkeypatch, capsys):
    rows = [
        row("v1-n0", split="validation"),
        row("t1-n0", split="test"),
        {
            **row("t1-c1", "fact_changed", split="test", subtype="date_changed"),
            "rewritten": "모레까지 보내드릴게요",
        },
    ]
    for r in rows[:2]:
        r["rewritten"] = "내일까지 보내드리겠습니다"
    data = write_jsonl(tmp_path / "pairs.jsonl", rows)
    monkeypatch.setattr(ev, "ARTIFACTS_DIR", tmp_path / "artifacts")
    assert ev.main(["--judge", "rule", "--run", "rule-test", "--data", str(data)]) == 0
    capsys.readouterr()
    out = json.loads(
        (tmp_path / "artifacts" / "runs" / "rule-test" / "eval.json").read_text(encoding="utf-8")
    )
    report = out["seeds"]["rule"]
    assert out["judge"] == "rule" and report["version"].startswith("rule:")
    assert report["test_at_0.5"]["violation_recall"] == 1.0
    assert report["test_at_0.5"]["false_positive_rate"] == 0.0


def test_rule_judge_needs_data(tmp_path, monkeypatch):
    monkeypatch.setattr(ev, "ARTIFACTS_DIR", tmp_path)
    with pytest.raises(SystemExit, match="--data"):
        ev.main(["--judge", "rule", "--run", "rule-test"])


# ---------------------------------------------------------------- 규칙 통과 목록의 출처 확인
def test_rule_passed_list_from_other_data_is_refused(tmp_path):
    listing = tmp_path / "pairs.rule-passed.txt"
    listing.write_text("t1-c1\n\nt1-n0\n", encoding="utf-8")
    ids, info = ev.load_rule_passed(listing, "abc")
    assert ids == {"t1-c1", "t1-n0"} and info["checked"] is False  # 요약이 없으면 확인하지 못했다고 적는다
    assert any("확인하지 못했습니다" in w for w in ev.list_warnings({**info, "in_test": 2}))

    summary = {"data": {"sha256": "abc"}, "validator_version": "rules-x"}
    listing.with_suffix(".json").write_text(json.dumps(summary), encoding="utf-8")
    _, info = ev.load_rule_passed(listing, "abc")
    assert info["checked"] is True and info["validator_version"] == "rules-x"
    assert ev.list_warnings({**info, "in_test": 2}) == []
    with pytest.raises(SystemExit, match="다른 데이터"):
        ev.load_rule_passed(listing, "zzz")


def test_rule_passed_list_matching_nothing_in_test_is_a_warning():
    info = {"file": "x", "ids": 3, "checked": True, "validator_version": "v", "in_test": 0}
    assert any("시험 묶음에 있는 것이 없습니다" in w for w in ev.list_warnings(info))
    assert ev.list_warnings(None) == []
