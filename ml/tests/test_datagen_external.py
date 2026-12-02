"""다른 회사 모델용 요청 쓰기(external.py)와 응답 읽기(--provider file) 테스트. 모델을 부르지 않는다.

.venv/Scripts/python.exe -m pytest ml/tests/test_datagen_external.py -q        # 저장소 맨 위에서
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ML_ROOT = Path(__file__).resolve().parents[1]
if str(ML_ROOT) not in sys.path:
    sys.path.insert(0, str(ML_ROOT))

from data.generate import cli, external, validate  # noqa: E402
from data.generate.plan import build_plan, load_config, parse_ratios, select_groups  # noqa: E402
from data.generate.providers.fake import FakeProvider  # noqa: E402
from data.generate.providers.file_provider import (  # noqa: E402
    FileProvider,
    ResponseFileError,
    parse_output,
)
from data.generate.schema import GenerationError  # noqa: E402

CONFIG = ML_ROOT / "configs" / "datagen-v2.json"
EVAL_CSV = "case_id,relation,original_text\nE001,팀장,오늘 정리해서 내일 오전까지 보내드릴게요.\n"
GROUPS = 40


@pytest.fixture(autouse=True)
def no_real_model(monkeypatch):
    monkeypatch.setitem(sys.modules, "anthropic", None)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)


@pytest.fixture
def eval_csv(tmp_path):
    path = tmp_path / "eval_cases.csv"
    path.write_text(EVAL_CSV, encoding="utf-8")
    return path


def read_rows(path):
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line]


def make_plan():
    config = load_config(CONFIG)
    return config, build_plan(
        config,
        groups=GROUPS,
        seed=42,
        ratios=parse_ratios(None, config),
        id_prefix=config["sources"]["anthropic"]["id_prefix"],
    )


def fake_responses(path, specs, *, model="model-a", as_text=False):
    """가짜 프로바이더의 출력을 다른 회사 응답처럼 적는다."""
    fake = FakeProvider()
    lines = []
    for spec in specs:
        out = fake.generate(spec, system="", user="").output
        output = {
            "draft": out.draft,
            "faithful": out.faithful,
            "restyled": out.restyled,
            "corrupted": [
                {"slot": c.slot, "subtype": c.subtype, "rewritten": c.rewritten, "labels": c.labels}
                for c in out.corrupted
            ],
        }
        if as_text:
            output = "```json\n" + json.dumps(output, ensure_ascii=False) + "\n```"
        lines.append(
            {"group_id": spec.group_id, "model": model, "output": output, "usage": {"input_tokens": 10}}
        )
    path.write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in lines), encoding="utf-8")


def test_export_writes_requests_schema_and_plan_for_test_groups_only(tmp_path):
    out = tmp_path / "req.jsonl"
    argv = [
        "export",
        "--config",
        str(CONFIG),
        "--groups",
        str(GROUPS),
        "--only-splits",
        "test",
        "--limit",
        "3",
    ]
    assert external.main([*argv, "--out", str(out)]) == 0
    rows = read_rows(out)
    _, plan = make_plan()
    want = [g.group_id for g in select_groups(plan, frozenset({"test"}))][:3]
    assert [r["group_id"] for r in rows] == want
    assert {r["split"] for r in rows} == {"test"}
    assert all(r["system"] and "[망가뜨릴 것]" in r["user"] for r in rows)
    schema = json.loads((tmp_path / "req.schema.json").read_text(encoding="utf-8"))
    assert schema["required"] == ["draft", "faithful", "restyled", "corrupted"]
    info = json.loads((tmp_path / "req.plan.json").read_text(encoding="utf-8"))
    assert info["requests"] == 3 and info["config_version"] == "datagen-v2" and info["groups"] == GROUPS


def test_parse_output_accepts_object_text_and_fenced_text():
    assert parse_output({"a": 1}) == {"a": 1}
    assert parse_output('{"a": 1}') == {"a": 1}
    assert parse_output('```json\n{"a": 1}\n```') == {"a": 1}
    with pytest.raises(GenerationError):
        parse_output("이건 JSON이 아니다")
    with pytest.raises(GenerationError):
        parse_output(3)


def test_response_file_rejects_duplicates_and_missing_fields(tmp_path):
    dup = tmp_path / "dup.jsonl"
    dup.write_text('{"group_id": "g1", "output": {}}\n{"group_id": "g1", "output": {}}\n', encoding="utf-8")
    with pytest.raises(ResponseFileError):
        FileProvider(responses=dup)
    missing = tmp_path / "missing.jsonl"
    missing.write_text('{"group_id": "g1"}\n', encoding="utf-8")
    with pytest.raises(ResponseFileError):
        FileProvider(responses=missing)


@pytest.mark.parametrize("as_text", [False, True])
def test_file_provider_builds_rows_only_for_answered_groups(tmp_path, eval_csv, as_text):
    _, plan = make_plan()
    tests = list(select_groups(plan, frozenset({"test"})))
    answered = tests[:4]
    responses = tmp_path / "responses.jsonl"
    fake_responses(responses, answered, as_text=as_text)
    out = tmp_path / "model-a.jsonl"
    argv = [
        "--provider", "file", "--config", str(CONFIG), "--groups", str(GROUPS), "--only-splits", "test",
        "--responses", str(responses), "--source-name", "model-a", "--out", str(out),
        "--eval-cases", str(eval_csv),
    ]  # fmt: skip
    assert cli.main(argv) == 0
    rows = read_rows(out)
    assert {r["group_id"] for r in rows} == {g.group_id for g in answered}
    assert {r["source"] for r in rows} == {"external-model-a"}
    assert {r["split"] for r in rows} == {"test"}
    report = validate.validate_rows(rows, eval_originals=[])
    assert report.ok, report.errors
    meta = json.loads(cli.meta_path(out).read_text(encoding="utf-8"))
    assert meta["fingerprint"]["model"] == "model-a" and meta["runs"][-1]["model_version"] == "model-a"
    assert cli.main(argv) == 0  # 다시 돌려도 이미 쓴 묶음은 건너뛴다
    assert len(read_rows(out)) == len(rows)


def test_file_provider_needs_responses_and_a_clean_source_name(tmp_path, capsys):
    base = [
        "--provider",
        "file",
        "--config",
        str(CONFIG),
        "--groups",
        "10",
        "--out",
        str(tmp_path / "o.jsonl"),
    ]
    assert cli.main(base) == 2
    assert "--responses" in capsys.readouterr().err
    responses = tmp_path / "r.jsonl"
    responses.write_text("", encoding="utf-8")
    assert cli.main([*base, "--responses", str(responses), "--source-name", "Model A!"]) == 2
    assert "--source-name" in capsys.readouterr().err


def test_pair_keeps_only_groups_in_both_files(tmp_path):
    def row(group, suffix, source, violation):
        labels = {
            "fact_changed": violation,
            "negation_flipped": False,
            "commitment_changed": False,
            "fact_added": False,
        }
        return {
            "pair_id": f"{group}-{suffix}",
            "group_id": group,
            "source": source,
            "split": "test",
            "labels": labels,
        }

    base = tmp_path / "base.jsonl"
    other = tmp_path / "other.jsonl"
    base_rows = [
        row("g1", "n0", "synthetic-v2", False),
        row("g1", "c1", "synthetic-v2", True),
        row("g2", "n0", "synthetic-v2", False),
    ]
    other_rows = [row("g1", "n0", "external-a", False), row("g3", "n0", "external-a", False)]
    for path, rows in ((base, base_rows), (other, other_rows)):
        path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    out = tmp_path / "paired"
    argv = ["pair", "--base", str(base), "--other", str(other), "--out", str(out)]
    assert external.main(argv) == 0
    assert [r["pair_id"] for r in read_rows(out / "base.jsonl")] == ["g1-n0", "g1-c1"]
    assert [r["pair_id"] for r in read_rows(out / "other.jsonl")] == ["g1-n0"]
    summary = json.loads((out / "pair.json").read_text(encoding="utf-8"))
    assert summary["groups"] == 1 and summary["base"]["violations"] == 1
