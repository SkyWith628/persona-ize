"""train_intermediate.py의 순수 로직 시험. torch·GPU 없이 돈다.

.venv/Scripts/python.exe -m pytest ml/tests/test_intermediate.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # ml/ (conftest 없이 여기서 잡는다)

import train_intermediate as ti  # noqa: E402

CONFIG = Path(__file__).resolve().parents[1] / "configs" / "intermediate-v1.json"


# ---------------------------------------------------------------- 라벨
def test_label_remap_same_order_is_identity():
    assert ti.label_remap(["entailment", "neutral", "contradiction"]) == [0, 1, 2]


def test_label_remap_reorders_by_name():
    # 원본이 0=모순, 1=함의, 2=중립이라면 우리 번호로는 2, 0, 1
    assert ti.label_remap(["contradiction", "entailment", "neutral"]) == [2, 0, 1]


@pytest.mark.parametrize("names", [["entailment", "neutral"], ["a", "b", "c"], ["entailment"] * 3])
def test_label_remap_rejects_unknown_names(names):
    with pytest.raises(ValueError):
        ti.label_remap(names)


def test_unify_labels_maps_and_drops_unlabelled_rows():
    kept, labels = ti.unify_labels([0, 2, -1, 1, None, 3, True], ["contradiction", "entailment", "neutral"])
    assert kept == [0, 1, 3]
    assert labels == [2, 1, 0]


def test_declared_sources_use_the_canonical_order():
    for names in ti.SOURCE_LABEL_NAMES.values():
        assert ti.label_remap(names) == [0, 1, 2]
    used = {dataset for files in ti.DATA_FILES.values() for dataset, _ in files}
    assert used == set(ti.SOURCE_LABEL_NAMES)


def test_parquet_label_names_reads_classlabel():
    meta = json.dumps({"info": {"features": {"label": {"names": ["a", "b"], "_type": "ClassLabel"}}}})
    assert ti.parquet_label_names(meta.encode()) == ["a", "b"]
    assert ti.parquet_label_names(None) is None
    assert ti.parquet_label_names(b"not json") is None
    assert ti.parquet_label_names(json.dumps({"info": {"features": {"label": {"dtype": "int64"}}}})) is None


def test_check_label_names_stops_on_mismatch():
    assert ti.check_label_names("klue", "f", None) == ti.SOURCE_LABEL_NAMES["klue"]
    assert ti.check_label_names("klue", "f", list(ti.LABELS)) == ti.LABELS
    with pytest.raises(ValueError):
        ti.check_label_names("kor_nli", "f", ["contradiction", "entailment", "neutral"])


def test_pick_subset():
    assert ti.pick_subset(10, None, 0) is None
    assert ti.pick_subset(10, 10, 0) is None
    subset = ti.pick_subset(100, 7, 3)
    assert subset == sorted(set(subset)) and len(subset) == 7
    assert subset == ti.pick_subset(100, 7, 3)
    assert subset != ti.pick_subset(100, 7, 4)


# ---------------------------------------------------------------- 설정
def test_defaults_match_the_bench_settings():
    cfg = ti.build_config(["klue/roberta-base"])
    assert (cfg["stage1"], cfg["stage2"]) == (True, True)
    assert (cfg["stage1_epochs"], cfg["stage2_epochs"]) == (1, 3)
    assert (cfg["batch"], cfg["max_len"], cfg["warmup"], cfg["weight_decay"]) == (32, 128, 0.06, 0.01)
    assert cfg["run_name"] == "intermediate"
    assert ti.resolve_lr(cfg, "klue/roberta-base") == 2e-5
    assert ti.resolve_lr(cfg, "klue/roberta-large") == 1e-5


def test_no_stage1_gives_baseline_run_name():
    cfg = ti.build_config(["m", "--no-stage1"])
    assert cfg["stage1"] is False and cfg["stage2"] is True
    assert cfg["run_name"] == "intermediate-no-stage1"


def test_lr_override_applies_to_every_model():
    cfg = ti.build_config(["klue/roberta-large", "--lr", "3e-5"])
    assert ti.resolve_lr(cfg, "klue/roberta-large") == 3e-5


def test_config_file_then_command_line():
    cfg = ti.build_config(["--config", str(CONFIG)])
    assert cfg["models"] == ["klue/roberta-base", "skt/A.X-Encoder-base", "beomi/KcELECTRA-base@v2022"]
    assert cfg["run_name"] == "intermediate-v1"
    for key, value in json.loads(CONFIG.read_text(encoding="utf-8")).items():
        if not key.startswith("_"):
            assert cfg[key] == value
    cfg = ti.build_config(["--config", str(CONFIG), "only/one", "--batch", "16", "--run-name", "x"])
    assert (cfg["models"], cfg["batch"], cfg["run_name"]) == (["only/one"], 16, "x")


def test_config_file_with_unknown_key_is_rejected(tmp_path):
    path = tmp_path / "c.json"
    path.write_text(json.dumps({"models": ["m"], "learning_rate": 1}), encoding="utf-8")
    with pytest.raises(SystemExit):
        ti.build_config(["--config", str(path)])


@pytest.mark.parametrize(
    "argv",
    [
        [],
        ["m", "m"],
        ["m", "--no-stage1", "--no-stage2"],
        ["m", "--resume", "--overwrite"],
        ["m", "--batch", "0"],
        ["m", "--run-name", "a/b"],
    ],
)
def test_bad_arguments_are_rejected(argv):
    with pytest.raises(SystemExit):
        ti.build_config(argv)


def test_model_spec_and_slug():
    assert ti.split_model_spec("beomi/KcELECTRA-base@v2022") == ("beomi/KcELECTRA-base", "v2022")
    assert ti.split_model_spec("klue/roberta-base") == ("klue/roberta-base", None)
    assert ti.model_slug("skt/A.X-Encoder-base") == "skt__A.X-Encoder-base"
    assert ti.model_slug("beomi/KcELECTRA-base@v2022") == "beomi__KcELECTRA-base--v2022"


def test_pair_format():
    assert ti.pair_format([1, 0, 0, 1, 0, 1]) == "ok"  # [CLS] a [SEP] b [SEP], <s> a </s> b </s>
    assert ti.pair_format([1, 0, 1, 1, 0, 1]) == "ok"  # RoBERTa식 </s></s>
    assert ti.pair_format([0, 0, 0]) == "none"  # KcELECTRA v2023의 tokenizer.json 그대로
    assert ti.pair_format([]) == "none"
    assert ti.pair_format([1, 0, 0, 0, 1]) == "partial"  # 문장 사이 구분이 없다
    assert ti.pair_format([0, 0, 1, 0, 1]) == "partial"
    assert ti.pair_format([1, 0, 1, 0]) == "partial"


class _FakeTokenizer:
    """특수 토큰을 붙이는 방식만 흉내 낸다. ids 100번대는 글, 그 아래는 특수 토큰."""

    cls_token, sep_token, cls_token_id, sep_token_id, is_fast = "[CLS]", "[SEP]", 1, 2, False

    def __init__(self, template):
        self.template = template

    def __call__(self, a, b, return_special_tokens_mask=False):
        ids = [{"A": 100, "B": 101}.get(t, t) for t in self.template]
        return {"input_ids": ids, "special_tokens_mask": [int(i < 100) for i in ids]}


def test_ensure_pair_format_leaves_working_tokenizers_alone():
    # A.X Encoder는 <cls>(5)·<sep>(3)이 있어도 <s>(0)·</s>(1)를 쓴다. 고치면 안 된다
    for template in ([1, "A", 2, "B", 2], [0, "A", 3, "B", 3], [0, "A", 2, 2, "B", 2]):
        assert ti.ensure_pair_format(_FakeTokenizer(template)) is False


def test_ensure_pair_format_stops_when_it_cannot_repair():
    with pytest.raises(ValueError):
        ti.ensure_pair_format(_FakeTokenizer(["A", "B"]))  # 빠른 토크나이저가 아니라 고칠 수 없다
    with pytest.raises(ValueError):
        ti.ensure_pair_format(_FakeTokenizer(["A", "B", 2]))  # 낯선 모양은 추측해서 고치지 않는다


def test_fingerprint_diff_names_what_changed():
    cfg = ti.build_config(["m"])
    saved = ti.fingerprint(cfg, "m", 2e-5)
    assert ti.fingerprint_diff(saved, ti.fingerprint(cfg, "m", 2e-5)) == []
    # 기록만 바꾸는 값은 이어 돌리기를 막지 않는다
    relaxed = ti.build_config(["m", "--resume", "--eval-every", "10", "--save-every", "7"])
    assert ti.fingerprint_diff(saved, ti.fingerprint(relaxed, "m", 2e-5)) == []
    changed = ti.build_config(["m", "--batch", "16", "--limit", "100"])
    assert ti.fingerprint_diff(saved, ti.fingerprint(changed, "m", 1e-5)) == ["batch", "limit", "lr"]


# ---------------------------------------------------------------- 스텝·남은 시간
def _plan(**overrides):
    cfg = ti.build_config(["m"])
    cfg.update(overrides)
    return ti.stage_plan(cfg, 942_854, 24_998)


def test_stage_plan_full_run():
    s1, s2 = _plan()
    assert (s1["name"], s1["steps_per_epoch"], s1["total_steps"]) == ("stage1", 29_465, 29_465)
    assert (s2["name"], s2["steps_per_epoch"], s2["total_steps"]) == ("stage2", 782, 2_346)


def test_stage_plan_skips_and_caps():
    (only,) = _plan(stage1=False)
    assert only["name"] == "stage2"
    s1, s2 = _plan(max_steps=300)
    assert (s1["total_steps"], s2["total_steps"]) == (300, 300)
    assert s2["steps_per_epoch"] == 782
    with pytest.raises(ValueError):
        ti.stage_plan(ti.build_config(["m"]), 0, 10)


def test_locate():
    assert ti.locate(0, 782) == (0, 0)
    assert ti.locate(781, 782) == (0, 781)
    assert ti.locate(782, 782) == (1, 0)
    assert ti.locate(2000, 782) == (2, 436)


def test_remaining_and_done_steps_add_up():
    plan = _plan()
    total = sum(st["total_steps"] for st in plan)
    for index, step in [(0, 0), (0, 12_345), (0, 29_465), (1, 0), (1, 1_000), (1, 2_346)]:
        assert ti.done_steps(plan, index, step) + ti.remaining_steps(plan, index, step) == total
    assert ti.remaining_steps(plan, 1, 2_346) == 0


def test_eta_seconds():
    assert ti.eta_seconds(0, 0.0, 100) is None
    assert ti.eta_seconds(100, 10.0, 0) == 0.0
    assert ti.eta_seconds(100, 10.0, 1_000) == pytest.approx(100.0)
    # 이어 돌린 실행: 이번 실행에서 잰 50스텝·5초만으로 어림한다
    assert ti.eta_seconds(50, 5.0, 31_811 - 12_050) == pytest.approx(1_976.1)


def test_is_epoch_end():
    stage = {"steps_per_epoch": 100, "total_steps": 250}
    assert [s for s in range(1, 251) if ti.is_epoch_end(s, stage)] == [100, 200, 250]


# ---------------------------------------------------------------- 이어 돌리기
def test_resume_position_without_checkpoint():
    assert ti.resume_position(None, _plan()) == (0, 0)


def test_resume_position_mid_stage_and_stage_boundary():
    plan = _plan()
    assert ti.resume_position({"stage": "stage1", "stage_step": 15_000}, plan) == (0, 15_000)
    assert ti.resume_position({"stage": "stage1", "stage_step": 29_465}, plan) == (1, 0)
    assert ti.resume_position({"stage": "stage2", "stage_step": 782}, plan) == (1, 782)
    # 마지막 단계가 끝난 자리: 학습은 건너뛰고 저장만 다시 한다
    assert ti.resume_position({"stage": "stage2", "stage_step": 2_346}, plan) == (1, 2_346)


def test_resume_position_rejects_checkpoints_from_another_plan():
    with pytest.raises(ValueError):
        ti.resume_position({"stage": "stage1", "stage_step": 10}, _plan(stage1=False))
    with pytest.raises(ValueError):
        ti.resume_position({"stage": "stage2", "stage_step": 9_999}, _plan())


def test_make_batches_is_deterministic_and_covers_every_row_once():
    lengths = [(i * 37) % 120 + 5 for i in range(1_003)]
    for bucket in (0, 5):
        batches = ti.make_batches(lengths, 32, seed=7, bucket_batches=bucket)
        assert batches == ti.make_batches(lengths, 32, seed=7, bucket_batches=bucket)
        assert batches != ti.make_batches(lengths, 32, seed=8, bucket_batches=bucket)
        assert len(batches) == 32  # ceil(1003 / 32)
        assert sorted(i for b in batches for i in b) == list(range(1_003))
        assert sorted(len(b) for b in batches)[1:] == [32] * 31


def test_resumed_epoch_continues_with_the_same_batches():
    lengths = [(i * 13) % 90 + 3 for i in range(640)]
    seed = ti.epoch_seed(42, 0, 0)
    first_run = ti.make_batches(lengths, 32, seed, 4)
    epoch, offset = ti.locate(13, 20)
    assert (epoch, offset) == (0, 13)
    again = ti.make_batches(lengths, 32, ti.epoch_seed(42, 0, epoch), 4)
    assert first_run[:offset] + again[offset:] == first_run
    seeds = {ti.epoch_seed(42, s, e) for s in range(2) for e in range(5)}
    assert len(seeds) == 10


def test_bucketing_narrows_the_length_spread_inside_a_batch():
    lengths = [(i * 7919) % 125 + 3 for i in range(3_200)]

    def padding(batches):
        return sum(max(lengths[i] for i in b) * len(b) - sum(lengths[i] for i in b) for b in batches)

    assert padding(ti.make_batches(lengths, 32, 1, 50)) < padding(ti.make_batches(lengths, 32, 1, 0)) / 4


# ---------------------------------------------------------------- 평가 요약·기록
def test_summarize_evals():
    def record(kind, stage, klue, epoch=None):
        return {"kind": kind, "stage": stage, "epoch": epoch, "acc": {"klue_val": klue, "xnli_val": 0.5}}

    evals = [
        record("periodic", "stage1", 0.60),
        record("stage_end", "stage1", 0.70),
        record("epoch_end", "stage2", 0.84, 1),
        record("epoch_end", "stage2", 0.87, 2),
        record("epoch_end", "stage2", 0.86, 3),
    ]
    out = ti.summarize_evals(evals)
    assert out["after_stage1"]["klue_val"] == 0.70
    assert out["stage2_epochs_klue_val"] == [0.84, 0.87, 0.86]
    assert (out["best_klue_val"], out["best_epoch"]) == (0.87, 2)
    assert out["final"]["klue_val"] == 0.86
    assert ti.summarize_evals([]) == {}
    assert "after_stage1" not in ti.summarize_evals(evals[2:])


def test_run_log_writes_progress_and_appends_events(tmp_path, capsys):
    log = ti.RunLog(tmp_path, {"model": "m", "status": "starting"})
    log.update(status="running", stage_step=10)
    log.update(stage_step=20)
    log.event("train", loss=0.5)
    log.event("eval", acc={"klue_val": 0.8})
    capsys.readouterr()
    progress = json.loads((tmp_path / "progress.json").read_text(encoding="utf-8"))
    assert (progress["model"], progress["status"], progress["stage_step"]) == ("m", "running", 20)
    assert not (tmp_path / "progress.json.tmp").exists()
    lines = [json.loads(x) for x in (tmp_path / "log.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [x["event"] for x in lines] == ["train", "eval"]


def test_preflight_skips_done_models_and_protects_old_results(tmp_path, capsys):
    done = tmp_path / ti.model_slug("a/done")
    done.mkdir()
    (done / "result.json").write_text(json.dumps({"status": "done"}), encoding="utf-8")
    failed = tmp_path / ti.model_slug("b/failed")
    failed.mkdir()
    (failed / "result.json").write_text(json.dumps({"status": "failed"}), encoding="utf-8")
    models = ["a/done", "b/failed", "c/new"]

    assert ti.preflight(ti.build_config([*models, "--resume"]), tmp_path) == ["b/failed", "c/new"]
    with pytest.raises(SystemExit):
        ti.preflight(ti.build_config(models), tmp_path)
    assert done.exists()
    assert ti.preflight(ti.build_config([*models, "--overwrite"]), tmp_path) == models
    assert not done.exists() and not failed.exists()
    capsys.readouterr()


def test_git_commit_prefers_explicit_then_environment(monkeypatch):
    monkeypatch.setenv("GIT_COMMIT", "from-env")
    assert ti.read_git_commit("explicit") == "explicit"
    assert ti.read_git_commit(None) == "from-env"
