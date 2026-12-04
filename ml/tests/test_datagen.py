"""합성 데이터 생성기(ml/data/generate) 테스트. 모델을 부르지 않는다.

.venv/Scripts/python.exe -m pytest ml/tests/test_datagen.py -q        # 저장소 맨 위에서
docker compose -f ml/docker-compose.yml run --rm train python -m pytest tests/test_datagen.py -q
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

import pytest

ML_ROOT = Path(__file__).resolve().parents[1]
if str(ML_ROOT) not in sys.path:
    sys.path.insert(0, str(ML_ROOT))

from data.generate import cli, paths, validate  # noqa: E402
from data.generate.plan import (  # noqa: E402
    GROUP_OVERRIDE_KEYS,
    ConfigError,
    build_plan,
    check_config,
    group_settings,
    load_config,
    parse_ratios,
    summarize,
)
from data.generate.prompt import load_prompts, render_user  # noqa: E402
from data.generate.providers.anthropic_provider import AnthropicProvider, output_model  # noqa: E402
from data.generate.providers.fake import FakeProvider  # noqa: E402
from data.generate.schema import ROW_KEYS, GenerationError, build_rows  # noqa: E402
from data.generate.taxonomy import LABELS, SUBTYPE_BY_KEY, SUBTYPES, conflicts  # noqa: E402

EVAL_CSV = "case_id,relation,original_text\nE001,팀장,오늘 정리해서 내일 오전까지 보내드릴게요.\n"


@pytest.fixture(autouse=True)
def no_real_model(monkeypatch):
    """이 파일의 어떤 테스트도 SDK를 불러오거나 키를 읽지 못하게 한다."""
    monkeypatch.setitem(sys.modules, "anthropic", None)  # import anthropic → ImportError
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)


@pytest.fixture
def config():
    return load_config(paths.DEFAULT_CONFIG)


@pytest.fixture
def eval_csv(tmp_path):
    path = tmp_path / "eval_cases.csv"
    path.write_text(EVAL_CSV, encoding="utf-8")
    return path


def make_plan(config, groups=120, seed=42, ratios=None, prefix="fake1"):
    return build_plan(config, groups=groups, seed=seed, ratios=parse_ratios(ratios, config), id_prefix=prefix)


def run_cli(*args, eval_csv=None):
    argv = [str(a) for a in args]
    if eval_csv is not None:
        argv += ["--eval-cases", str(eval_csv)]
    return cli.main(argv)


def read_rows(path):
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line]


def write_rows(path, rows):
    Path(path).write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")


# ---------------------------------------------------------------- 계획
def test_plan_is_deterministic_and_prefix_stable(config):
    small = make_plan(config, groups=100)
    again = make_plan(config, groups=100)
    large = make_plan(config, groups=400)
    assert small.groups == again.groups
    assert large.groups[:100] == small.groups  # --groups를 늘려도 앞쪽은 그대로
    assert make_plan(config, groups=100, seed=7).groups != small.groups


def test_templates_are_disjoint_across_splits(config):
    plan = make_plan(config, groups=600)
    used: dict[str, set[str]] = {}
    for g in plan.groups:
        used.setdefault(g.split, set()).add(g.scenario.template_id)
        assert plan.template_split[g.scenario.template_id] == g.split
    assert set(used) == {"train", "validation", "test"}
    names = list(used)
    for i, a in enumerate(names):
        for b in names[i + 1 :]:
            assert not used[a] & used[b]
    assert set(plan.template_split) == {t["id"] for t in config["templates"]}


def test_split_sizes_follow_ratios(config):
    plan = make_plan(config, groups=200, ratios="train=0.7,validation=0.2,test=0.1")
    counts = Counter(g.split for g in plan.groups)
    assert counts == {"train": 140, "validation": 40, "test": 20}
    assert parse_ratios("8,1,1", config) == pytest.approx({"train": 0.8, "validation": 0.1, "test": 0.1})


def test_group_shape_and_subtype_balance(config):
    plan = make_plan(config, groups=600)
    for g in plan.groups:
        keys = [c.subtype for c in g.corruptions]
        assert len(keys) in (3, 4) and len(set(keys)) == len(keys)
        assert not any(conflicts(a, b) for a in keys for b in keys)
        for c in g.corruptions:
            st = SUBTYPE_BY_KEY[c.subtype]
            assert c.labels[st.label]  # 망가뜨린 종류의 라벨은 반드시 켜진다
            assert set(st.requires) <= set(g.features)
            assert not c.minimal_edit or st.minimal_edit_ok
            if c.subtype == "promise_to_ack":  # 기한까지 사라지면 라벨이 둘
                assert c.labels["fact_changed"] is bool(g.promise_deadline)
            else:
                assert sum(c.labels.values()) == 1
    s = summarize(plan)
    assert set(s["subtypes"]) == {st.key for st in SUBTYPES}
    assert max(s["subtypes"].values()) - min(s["subtypes"].values()) <= 0.1 * max(s["subtypes"].values())
    assert s["pairs"] == s["normal_pairs"] + s["violation_pairs"]
    assert s["normal_restyled"] == 300 and s["violation_minimal_edit"] > 0 and s["violation_multi_label"] > 0


def test_hundred_groups_is_about_five_hundred_pairs(config):
    assert summarize(make_plan(config, groups=100))["pairs"] == 500


def test_prompt_mentions_every_requested_corruption(config):
    plan = make_plan(config, groups=40, prefix="syn1")
    prompts = load_prompts(config["prompt_version"])
    for name in LABELS:
        assert name in prompts.system
    for st in SUBTYPES:
        assert f"`{st.key}`" in prompts.system
    assert "사실이 아닌데요" in prompts.system  # 예의 표현과 사유를 가르는 기준
    for g in plan.groups:
        user = render_user(g, prompts)
        assert "{" not in user and g.scenario.situation in user
        for c in g.corruptions:
            assert f"{c.slot}. subtype={c.subtype}" in user


# ---------------------------------------------------------------- 가짜 프로바이더로 끝까지
def test_fake_end_to_end_generate_then_validate(tmp_path, eval_csv, config, capsys):
    out = tmp_path / "data.jsonl"
    assert run_cli("--provider", "fake", "--groups", 120, "--seed", 3, "--out", out, eval_csv=eval_csv) == 0
    rows = read_rows(out)
    plan = make_plan(config, groups=120, seed=3)
    assert len(rows) == summarize(plan)["pairs"]
    assert all(tuple(r) == ROW_KEYS for r in rows)  # 설계서의 키와 순서
    assert all(r["source"] == "fake-v1" and r["human_verified"] is False for r in rows)
    assert {r["pair_id"].rsplit("-", 1)[1][0] for r in rows} == {"n", "c"}

    report = validate.validate_file(out, eval_cases=eval_csv)
    assert report.ok, report.errors
    assert report.stats["hard"].keys() == {"restyled_normal", "minimal_edit"}
    assert any("가짜" in w for w in report.warnings)
    assert validate.main([str(out), "--eval-cases", str(eval_csv)]) == 0
    assert "검사 통과" in capsys.readouterr().out


def test_rows_keep_groups_and_templates_in_one_split(tmp_path, eval_csv):
    out = tmp_path / "data.jsonl"
    assert run_cli("--provider", "fake", "--groups", 300, "--out", out, eval_csv=eval_csv) == 0
    group_split: dict[str, set[str]] = {}
    template_split: dict[str, set[str]] = {}
    for r in read_rows(out):
        group_split.setdefault(r["group_id"], set()).add(r["split"])
        template_split.setdefault(r["meta"]["template_id"], set()).add(r["split"])
    assert all(len(s) == 1 for s in group_split.values())
    assert all(len(s) == 1 for s in template_split.values())
    assert {next(iter(s)) for s in group_split.values()} == {"train", "validation", "test"}


def test_fake_output_is_deterministic(tmp_path, eval_csv):
    a, b = tmp_path / "a.jsonl", tmp_path / "b.jsonl"
    for out in (a, b):
        assert run_cli("--provider", "fake", "--groups", 30, "--out", out, eval_csv=eval_csv) == 0
    assert a.read_bytes() == b.read_bytes()


# ---------------------------------------------------------------- 이어 만들기
class CountingFake(FakeProvider):
    instances: list[CountingFake] = []

    def __init__(self):
        super().__init__()
        CountingFake.instances.append(self)


@pytest.fixture
def counting(monkeypatch):
    CountingFake.instances = []
    monkeypatch.setattr(cli, "make_provider", lambda name, settings=None: CountingFake())
    return CountingFake


def test_resume_skips_groups_already_written(tmp_path, eval_csv, counting):
    out, whole = tmp_path / "data.jsonl", tmp_path / "whole.jsonl"
    base = ("--provider", "fake", "--groups", 50, "--out", out)
    assert run_cli(*base, "--max-calls", 20, eval_csv=eval_csv) == 0
    assert len({r["group_id"] for r in read_rows(out)}) == 20
    assert run_cli(*base, eval_csv=eval_csv) == 0
    assert run_cli(*base, eval_csv=eval_csv) == 0  # 다 만든 뒤에는 부르지 않는다
    assert [p.calls for p in counting.instances] == [20, 30, 0]

    assert run_cli("--provider", "fake", "--groups", 50, "--out", whole, eval_csv=eval_csv) == 0
    assert out.read_bytes() == whole.read_bytes()  # 나눠 만든 것과 한 번에 만든 것이 같다
    assert len(json.loads(cli.meta_path(out).read_text(encoding="utf-8"))["runs"]) == 3


def test_resume_repairs_a_truncated_last_group(tmp_path, eval_csv, counting):
    out = tmp_path / "data.jsonl"
    base = ("--provider", "fake", "--groups", 10, "--out", out)
    assert run_cli(*base, eval_csv=eval_csv) == 0
    full = out.read_bytes()
    out.write_bytes(full[:-25])  # 마지막 줄이 쓰다 끊겼다
    assert run_cli(*base, eval_csv=eval_csv) == 0
    assert out.read_bytes() == full
    assert counting.instances[-1].calls == 1


def test_resume_refuses_different_conditions(tmp_path, eval_csv, counting, capsys):
    out = tmp_path / "data.jsonl"
    assert run_cli("--provider", "fake", "--groups", 10, "--out", out, eval_csv=eval_csv) == 0
    before = out.read_bytes()
    assert run_cli("--provider", "fake", "--groups", 10, "--seed", 9, "--out", out, eval_csv=eval_csv) == 2
    assert "이어 만들 수 없습니다" in capsys.readouterr().err
    assert out.read_bytes() == before and len(counting.instances) == 1


# ---------------------------------------------------------------- dry-run과 지출 문
@pytest.fixture
def no_provider(monkeypatch):
    def boom(*args, **kwargs):
        raise AssertionError("프로바이더를 만들면 안 된다")

    monkeypatch.setattr(cli, "make_provider", boom)


@pytest.mark.parametrize("provider", ["fake", "anthropic"])
def test_dry_run_prints_plan_and_calls_nothing(tmp_path, no_provider, capsys, provider):
    out = tmp_path / "sub" / "data.jsonl"
    assert run_cli("--provider", provider, "--groups", 100, "--out", out, "--dry-run") == 0
    printed = capsys.readouterr().out
    for expected in (
        "묶음(초안): 100개",
        "호출: 100회",
        "쌍: 500개",
        "promise_to_ack",
        "validation",
        "예산 승인",
    ):
        assert expected in printed
    assert not out.exists() and not out.parent.exists()


@pytest.mark.parametrize(
    "flags",
    [
        (),
        ("--yes-spend",),
        ("--max-calls", "5"),
        ("--yes-spend", "--max-calls", "0"),
        ("--yes-spend", "--max-calls", "5"),  # 설정 파일에 모델 이름이 없으므로 --model도 있어야 한다
    ],
)
def test_anthropic_refuses_without_guard_flags(tmp_path, no_provider, capsys, flags):
    out = tmp_path / "data.jsonl"
    assert run_cli("--provider", "anthropic", "--groups", 5, "--out", out, *flags) == 2
    assert "실제 모델을 부르지 않았습니다" in capsys.readouterr().err
    assert not out.exists()


def test_config_has_no_default_model(config):
    assert config["anthropic"]["model"] is None


# ---------------------------------------------------------------- anthropic 프로바이더 (가짜 클라이언트)
class MockMessages:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls: list[dict] = []

    def parse(self, **kwargs):
        self.calls.append(kwargs)
        return self.responses.pop(0)


def canned_payload(spec):
    """가짜 프로바이더의 출력을 모델이 돌려준 JSON처럼 만든다."""
    out = FakeProvider().generate(spec, system="", user="").output
    return {
        "draft": out.draft,
        "faithful": out.faithful,
        "restyled": out.restyled,
        "corrupted": [
            {"slot": c.slot, "subtype": c.subtype, "rewritten": c.rewritten, "labels": c.labels}
            for c in out.corrupted
        ],
    }


def response(parsed, stop_reason="end_turn"):
    usage = SimpleNamespace(
        input_tokens=1200, output_tokens=300, cache_read_input_tokens=900, cache_creation_input_tokens=None
    )
    return SimpleNamespace(stop_reason=stop_reason, parsed_output=parsed, usage=usage, model="mock-model-1")


def mock_provider(responses):
    messages = MockMessages(responses)
    provider = AnthropicProvider(
        model="mock-model", effort="low", max_tokens=1234, client=SimpleNamespace(messages=messages)
    )
    return provider, messages


def test_anthropic_provider_parses_canned_response(config):
    pytest.importorskip("pydantic")
    spec = make_plan(config, groups=8, prefix="syn1").groups[7]
    payload = canned_payload(spec)
    provider, messages = mock_provider([response(output_model().model_validate(payload))])
    result = provider.generate(spec, system="SYS", user="USER")

    call = messages.calls[0]
    assert call["model"] == "mock-model" and call["max_tokens"] == 1234
    assert call["output_config"] == {"effort": "low"}
    assert call["system"] == [{"type": "text", "text": "SYS", "cache_control": {"type": "ephemeral"}}]
    assert call["messages"] == [{"role": "user", "content": "USER"}]
    schema = call["output_format"].model_json_schema()
    assert set(schema["properties"]) == {"draft", "faithful", "restyled", "corrupted"}

    assert result.output.draft == payload["draft"] and len(result.output.corrupted) == len(spec.corruptions)
    assert result.model_version == "mock-model-1"
    assert result.usage == {
        "input_tokens": 1200,
        "output_tokens": 300,
        "cache_read_input_tokens": 900,
        "cache_creation_input_tokens": 0,
    }
    rows, rejects = build_rows(spec, result.output, source="synthetic-v1")
    assert len(rows) == spec.pair_count and not rejects


@pytest.mark.parametrize("stop_reason", ["refusal", "max_tokens"])
def test_anthropic_provider_raises_on_bad_stop(config, stop_reason):
    pytest.importorskip("pydantic")
    spec = make_plan(config, groups=1, prefix="syn1").groups[0]
    provider, _ = mock_provider([response(canned_payload(spec), stop_reason)])
    with pytest.raises(GenerationError):
        provider.generate(spec, system="S", user="U")
    provider, _ = mock_provider([response(None)])
    with pytest.raises(GenerationError):
        provider.generate(spec, system="S", user="U")


def test_anthropic_provider_turns_a_truncated_output_into_a_failed_group(config):
    """2026-11-30: 잘린 출력은 SDK 안의 JSON 해석에서 터져 생성 전체를 멈췄다(495/1,250묶음)."""

    class TruncatedMessages:
        def parse(self, **kwargs):
            raise ValueError("Invalid JSON: EOF while parsing a value")

    spec = make_plan(config, groups=1, prefix="syn1").groups[0]
    provider = AnthropicProvider(
        model="mock-model", effort="low", max_tokens=10, client=SimpleNamespace(messages=TruncatedMessages())
    )
    with pytest.raises(GenerationError, match="ValueError") as caught:
        provider.generate(spec, system="S", user="U")
    assert "EOF" not in str(caught.value)


def test_anthropic_cli_with_mock_client_respects_max_calls(tmp_path, eval_csv, config, monkeypatch):
    pytest.importorskip("pydantic")
    plan = make_plan(config, groups=6, prefix="syn1")
    provider, messages = mock_provider([response(canned_payload(g)) for g in plan.groups])
    seen: dict = {}

    def fake_make(name, settings=None):
        seen.update(name=name, settings=settings)
        return provider

    monkeypatch.setattr(cli, "make_provider", fake_make)
    out = tmp_path / "syn.jsonl"
    args = ("--provider", "anthropic", "--groups", 6, "--out", out, "--model", "mock-model")
    assert run_cli(*args, "--yes-spend", "--max-calls", 4, eval_csv=eval_csv) == 0
    assert seen["name"] == "anthropic" and seen["settings"]["model"] == "mock-model"
    assert seen["settings"]["effort"] == config["anthropic"]["effort"]
    assert len(messages.calls) == 4  # 상한에서 멈춘다
    rows = read_rows(out)
    assert {r["group_id"] for r in rows} == {g.group_id for g in plan.groups[:4]}
    assert all(r["source"] == "synthetic-v1" and r["pair_id"].startswith("syn1-") for r in rows)
    assert validate.validate_file(out, eval_cases=eval_csv).ok
    meta = json.loads(cli.meta_path(out).read_text(encoding="utf-8"))
    assert meta["fingerprint"]["model"] == "mock-model"
    assert meta["runs"][0]["usage"]["input_tokens"] == 4 * 1200


# ---------------------------------------------------------------- 줄 만들기
def test_pairs_whose_labels_disagree_with_plan_are_rejected(config):
    spec = next(g for g in make_plan(config, groups=20).groups if len(g.corruptions) == 4)
    out = FakeProvider().generate(spec, system="", user="").output
    bad = list(out.corrupted)
    bad[0] = type(bad[0])(bad[0].slot, bad[0].subtype, bad[0].rewritten, dict.fromkeys(LABELS, True))
    bad[1] = type(bad[1])(bad[1].slot, bad[1].subtype, out.draft, bad[1].labels)  # 초안과 같다
    bad.pop()  # 마지막 것은 아예 안 왔다
    rows, rejects = build_rows(spec, type(out)(out.draft, out.faithful, out.restyled, tuple(bad)), source="x")
    assert len(rejects) == 3 and len(rows) == spec.pair_count - 3
    assert {r["pair_id"].rsplit("-", 1)[1] for r in rejects} == {"c1", "c2", "c4"}


def test_group_overlapping_eval_cases_is_dropped(config, eval_csv):
    spec = make_plan(config, groups=1).groups[0]
    out = FakeProvider().generate(spec, system="", user="").output
    keys = paths.eval_keys(paths.load_eval_originals(eval_csv))
    leaked = type(out)(
        "오늘 정리해서 내일 오전까지 보내드릴게요!!", out.faithful, out.restyled, out.corrupted
    )
    with pytest.raises(GenerationError, match="평가 사례"):
        build_rows(spec, leaked, source="x", eval_keys=keys)


def test_repo_eval_cases_are_readable():
    if not paths.DEFAULT_EVAL_CASES.is_file():
        pytest.skip("컨테이너에서는 evals/가 안 보인다")
    originals = paths.load_eval_originals(paths.DEFAULT_EVAL_CASES)
    assert len(originals) == 60 and all(o.strip() for o in originals)


# ---------------------------------------------------------------- 검사기가 잡는 것
@pytest.fixture
def good_rows(tmp_path, eval_csv):
    out = tmp_path / "good.jsonl"
    assert run_cli("--provider", "fake", "--groups", 100, "--out", out, eval_csv=eval_csv) == 0
    return read_rows(out)


def first(rows, pred):
    return next(r for r in rows if pred(r))


def break_label_on_normal(rows):
    first(rows, lambda r: r["corruption"] is None)["labels"]["fact_added"] = True


def break_label_off_violation(rows):
    row = first(rows, lambda r: r["corruption"] is not None)
    row["labels"][row["corruption"]["type"]] = False


def break_wrong_type(rows):
    first(rows, lambda r: r["corruption"] and r["corruption"]["subtype"] == "reason_added")["corruption"][
        "type"
    ] = "fact_changed"


def break_stray_label(rows):
    first(rows, lambda r: r["corruption"] and r["corruption"]["subtype"] == "date_changed")["labels"][
        "fact_added"
    ] = True


def break_identical(rows):
    row = first(rows, lambda r: r["corruption"] is not None)
    row["rewritten"] = row["original"]


def break_group_split(rows):
    row = first(rows, lambda r: r["split"] == "train" and r["corruption"] is not None)
    row["split"] = "test"


def break_template_split(rows):
    counts = Counter(r["meta"]["template_id"] for r in rows if r["pair_id"].endswith("-n0"))
    group = first(rows, lambda r: r["split"] == "train" and counts[r["meta"]["template_id"]] > 1)["group_id"]
    for r in rows:
        if r["group_id"] == group:
            r["split"] = "validation"


def break_eval_overlap(rows):
    group = rows[0]["group_id"]
    for r in rows:
        if r["group_id"] == group:
            r["original"] = "오늘 정리해서 내일 오전까지 보내드릴게요"


def break_duplicate_pair(rows):
    copy = json.loads(json.dumps(rows[0]))
    copy["pair_id"] = rows[0]["group_id"] + "-n9"
    rows.append(copy)


def break_duplicate_draft(rows):
    a = rows[0]["group_id"]
    other = first(rows, lambda r: r["group_id"] != a and r["split"] != rows[0]["split"])["group_id"]
    for r in rows:
        if r["group_id"] == other:
            r["original"] = rows[0]["original"]


def break_schema(rows):
    del rows[3]["human_verified"]
    rows[4]["extra"] = 1
    rows[5]["labels"]["fact_changed"] = "yes"


def break_no_normal(rows):
    group = rows[0]["group_id"]
    rows[:] = [r for r in rows if not (r["group_id"] == group and r["corruption"] is None)]


@pytest.mark.parametrize(
    ("breaker", "kind"),
    [
        (break_label_on_normal, "labels"),
        (break_label_off_violation, "labels"),
        (break_wrong_type, "labels"),
        (break_stray_label, "labels"),
        (break_identical, "identical"),
        (break_group_split, "group_split"),
        (break_template_split, "template_split"),
        (break_eval_overlap, "eval_overlap"),
        (break_duplicate_pair, "duplicate"),
        (break_duplicate_draft, "leak"),
        (break_schema, "schema"),
        (break_no_normal, "group"),
    ],
)
def test_validator_catches(tmp_path, eval_csv, good_rows, capsys, breaker, kind):
    breaker(good_rows)
    path = tmp_path / "bad.jsonl"
    write_rows(path, good_rows)
    report = validate.validate_file(path, eval_cases=eval_csv)
    assert kind in report.kinds(), report.errors
    assert validate.main([str(path), "--eval-cases", str(eval_csv)]) == 1
    assert "검사 실패" in capsys.readouterr().out


def test_validator_exit_codes_for_missing_and_broken_files(tmp_path, eval_csv):
    assert validate.main([str(tmp_path / "nope.jsonl")]) == 2
    broken = tmp_path / "broken.jsonl"
    broken.write_text("{not json\n", encoding="utf-8")
    assert validate.main([str(broken), "--no-eval-check"]) == 1
    empty = tmp_path / "empty.jsonl"
    empty.write_text("", encoding="utf-8")
    assert validate.main([str(empty), "--eval-cases", str(eval_csv)]) == 1


# ---------------------------------------------------------------- 묶음별 구성 (datagen-v2)
V2_CONFIG = paths.CONFIGS_DIR / "datagen-v2.json"


@pytest.fixture
def config_v2():
    return load_config(V2_CONFIG)


def test_config_without_by_split_uses_group_values_for_every_split(config):
    base = {key: config["group"][key] for key in GROUP_OVERRIDE_KEYS}
    assert all(group_settings(config, name) == base for name in ("train", "validation", "test"))


def test_v2_differs_from_v1_only_in_names_splits_and_by_split(config, config_v2):
    changed = {k for k in config if config[k] != config_v2[k]}
    assert changed == {"version", "sources", "splits", "group"}
    assert config_v2["prompt_version"] == config["prompt_version"]  # 프롬프트는 그대로 쓴다
    assert {k: v for k, v in config_v2["group"].items() if k != "by_split"} == config["group"]


def test_v3_is_v2_with_a_new_prompt_and_the_same_plan(config_v2):
    # v3는 학습 묶음용: 프롬프트만 새 버전이고 계획은 v2와 같아야 v2의 평가 묶음과 함께 쓸 수 있다
    config_v3 = load_config(paths.CONFIGS_DIR / "datagen-v3.json")
    changed = {k for k in config_v2 if config_v2[k] != config_v3[k]}
    assert changed == {"version", "sources", "prompt_version"}
    assert config_v3["prompt_version"] == "datagen-v2"
    assert (
        make_plan(config_v3, groups=2000, prefix="p").groups
        == make_plan(config_v2, groups=2000, prefix="p").groups
    )


def test_prompt_v2_keeps_minimal_edits_in_the_target_register(config):
    old, new = load_prompts("datagen-v1"), load_prompts("datagen-v2")
    assert old.digest != new.digest and old.user_template == new.user_template
    assert {k: v for k, v in old.terms.items() if k != "minimal_note"} == {
        k: v for k, v in new.terms.items() if k != "minimal_note"
    }
    assert "draft 그대로" in old.terms["minimal_note"]
    assert "faithful" in new.terms["minimal_note"] and "draft" not in new.terms["minimal_note"]
    assert "`draft`로 되돌리지 않습니다" in new.system
    plan = make_plan(config, groups=40, prefix="syn3")
    minimal = [g for g in plan.groups if any(c.minimal_edit for c in g.corruptions)]
    assert minimal and all("faithful을 글자 그대로" in render_user(g, new) for g in minimal)
    for st in SUBTYPES:
        assert f"`{st.key}`" in new.system


def test_v2_evaluation_splits_are_normal_heavy_and_train_is_unchanged(config_v2):
    plan = make_plan(config_v2, groups=400, prefix="fake2")
    for g in plan.groups:
        if g.split == "train":
            assert len(g.corruptions) in (3, 4)
        else:
            assert len(g.corruptions) == 1 and g.restyled_normal  # 초안마다 정상 2 + 위반 1
    train = [g for g in plan.groups if g.split == "train"]
    assert 0 < sum(g.restyled_normal for g in train) < len(train)


def test_v2_two_thousand_groups_reach_the_design_test_set(config_v2):
    # 설계서 "시험 A": 위반 300 + 정상 1,000 이상. 검증 묶음의 정상 500쌍이면 오탐 1%가 5건이다
    splits = summarize(make_plan(config_v2, groups=2000, prefix="syn2"))["splits"]
    assert (splits["test"]["normal"], splits["test"]["violation"]) == (1000, 500)
    assert (splits["validation"]["normal"], splits["validation"]["violation"]) == (500, 250)
    assert splits["train"]["groups"] == 1250


def test_v2_evaluation_splits_still_cover_every_subtype(config_v2):
    plan = make_plan(config_v2, groups=2000, prefix="syn2")
    for name in ("validation", "test"):
        counts = Counter(c.subtype for g in plan.groups if g.split == name for c in g.corruptions)
        assert set(counts) == {s.key for s in SUBTYPES}
        assert max(counts.values()) - min(counts.values()) <= 1


@pytest.mark.parametrize(
    "by_split",
    [
        {"dev": {"corruptions_per_group": [1]}},
        {"test": {"corruptions_per_group": [0]}},
        {"test": {"restyled_normal_rate": 1.5}},
        {"test": {"normals_per_group": 3}},
    ],
)
def test_bad_by_split_is_a_config_error(config, by_split):
    config["group"]["by_split"] = by_split
    with pytest.raises(ConfigError):
        check_config(config)


def test_fake_end_to_end_with_v2_config(tmp_path, eval_csv):
    out = tmp_path / "data.jsonl"
    assert (
        run_cli("--provider", "fake", "--config", V2_CONFIG, "--groups", 160, "--out", out, eval_csv=eval_csv)
        == 0
    )
    rows = read_rows(out)
    assert all(r["source"] == "fake-v2" and r["pair_id"].startswith("fake2-") for r in rows)
    report = validate.validate_file(out, eval_cases=eval_csv)
    assert report.ok, report.errors
    test_rows = [r for r in rows if r["split"] == "test"]
    normal = sum(1 for r in test_rows if r["corruption"] is None)
    assert normal == 2 * (len(test_rows) - normal)


# ---------------------------------------------------------------- --only-splits
def test_only_splits_generates_those_groups_then_the_rest_resumes(tmp_path, eval_csv, counting):
    staged, whole = tmp_path / "staged.jsonl", tmp_path / "whole.jsonl"
    common = ("--provider", "fake", "--config", V2_CONFIG, "--groups", 80)
    assert run_cli(*common, "--out", staged, "--only-splits", "validation,test", eval_csv=eval_csv) == 0
    first = read_rows(staged)
    assert {r["split"] for r in first} == {"validation", "test"}

    assert run_cli(*common, "--out", staged, eval_csv=eval_csv) == 0  # 옵션을 떼면 나머지를 이어 만든다
    assert [p.calls for p in counting.instances] == [30, 50]  # 80묶음의 12.5% + 25%, 그리고 나머지
    assert run_cli(*common, "--out", whole, eval_csv=eval_csv) == 0
    by_id = {r["pair_id"]: r for r in read_rows(staged)}
    assert by_id == {r["pair_id"]: r for r in read_rows(whole)}  # 나눠 만들어도 내용은 같다
    assert validate.validate_file(staged, eval_cases=eval_csv).ok


def test_only_splits_dry_run_counts_only_those_calls(tmp_path, no_provider, capsys):
    out = tmp_path / "data.jsonl"
    args = ("--provider", "anthropic", "--config", V2_CONFIG, "--groups", 2000, "--out", out, "--dry-run")
    assert run_cli(*args, "--only-splits", "validation,test") == 0
    printed = capsys.readouterr().out
    assert "묶음(초안): 2000개" in printed and "호출: 750회" in printed


def test_only_splits_rejects_unknown_names(tmp_path, no_provider, capsys):
    assert run_cli("--groups", 10, "--out", tmp_path / "d.jsonl", "--only-splits", "dev", "--dry-run") == 2
    assert "--only-splits" in capsys.readouterr().err


# ---------------------------------------------------------------- 진행 파일 (monitor/datagen.html이 읽는다)
def test_progress_file_follows_the_run(tmp_path, eval_csv):
    out = tmp_path / "data.jsonl"
    base = ("--provider", "fake", "--groups", 40, "--out", out)
    assert run_cli(*base, "--max-calls", 15, eval_csv=eval_csv) == 0
    first = json.loads(cli.progress_path(out).read_text(encoding="utf-8"))
    assert (first["status"], first["groups_done"], first["groups_total"]) == ("stopped_by_cap", 15, 40)
    assert first["run_calls"] == 15 and first["run_calls_max"] == 15 and first["usage"]

    assert run_cli(*base, eval_csv=eval_csv) == 0
    second = json.loads(cli.progress_path(out).read_text(encoding="utf-8"))
    assert (second["status"], second["groups_done"], second["run_calls"]) == ("done", 40, 25)
    assert second["updated"] >= second["started"]


def test_progress_file_counts_only_the_selected_splits(tmp_path, eval_csv):
    out = tmp_path / "data.jsonl"
    args = ("--provider", "fake", "--config", V2_CONFIG, "--groups", 80, "--out", out)
    assert run_cli(*args, "--only-splits", "validation,test", eval_csv=eval_csv) == 0
    progress = json.loads(cli.progress_path(out).read_text(encoding="utf-8"))
    assert progress["only_splits"] == ["test", "validation"]
    assert (progress["groups_done"], progress["groups_total"]) == (30, 30)
