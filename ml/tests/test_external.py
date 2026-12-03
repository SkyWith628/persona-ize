"""다른 모델로 같은 합성 쌍 만들기(data/generate/external.py) 테스트. 모델을 부르지 않는다.

python -m pytest ml/tests/test_external.py -q        # 저장소 맨 위에서
"""

from __future__ import annotations

import json
import sys
from dataclasses import asdict
from pathlib import Path

ML_ROOT = Path(__file__).resolve().parents[1]
if str(ML_ROOT) not in sys.path:
    sys.path.insert(0, str(ML_ROOT))

import merge_data  # noqa: E402
from data.generate import cli, external, validate  # noqa: E402
from data.generate.plan import build_plan, load_config, parse_ratios  # noqa: E402
from data.generate.providers.fake import FakeProvider  # noqa: E402

CONFIG = ML_ROOT / "configs" / "datagen-v2.json"
EVAL_CSV = "case_id,relation,original_text\nE001,팀장,오늘 정리해서 내일 오전까지 보내드릴게요.\n"


def _export(tmp_path: Path, *extra: str) -> Path:
    out = tmp_path / "req"
    code = external.main(
        [
            "export",
            "--config",
            str(CONFIG),
            "--groups",
            "200",
            "--seed",
            "7",
            "--sample",
            "12",
            "--batch",
            "5",
        ]
        + ["--out-dir", str(out), *extra]
    )
    assert code == 0
    return out


def _fake_answers(out: Path) -> list[dict]:
    """export가 고른 요청에 가짜 프로바이더로 답한다(다른 모델이 답한 셈)."""
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    config = load_config(CONFIG)
    plan = build_plan(config, groups=200, seed=7, ratios=parse_ratios(None, config), id_prefix="any")
    by_index = {g.index: g for g in plan.groups}
    fake = FakeProvider()
    answers = []
    for index in manifest["indices"]:
        result = fake.generate(by_index[index], system="", user="")
        o = result.output
        answers.append(
            {
                "request_id": f"r-{index:06d}",
                "draft": o.draft,
                "faithful": o.faithful,
                "restyled": o.restyled,
                "corrupted": [asdict(c) for c in o.corrupted],
            }
        )
    return answers


def test_export_writes_batches_and_a_manifest_from_the_test_split_only(tmp_path):
    out = _export(tmp_path)
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["config"] == "configs/datagen-v2.json"
    assert len(manifest["indices"]) == 12
    assert [b["file"] for b in manifest["batches"]] == ["batch-01.md", "batch-02.md", "batch-03.md"]
    text = (out / "batch-01.md").read_text(encoding="utf-8")
    assert text.count("# [요청] r-") == 5
    assert "JSON 배열 하나만" in text
    # 같은 설정·시드로 다시 내보내면 같은 요청이다 (계획이 결정적)
    again = _export(tmp_path / "again")
    assert json.loads((again / "manifest.json").read_text(encoding="utf-8"))["indices"] == manifest["indices"]


def test_export_refuses_to_overwrite_without_the_flag(tmp_path, capsys):
    _export(tmp_path)
    code = external.main(
        [
            "export",
            "--config",
            str(CONFIG),
            "--groups",
            "200",
            "--seed",
            "7",
            "--out-dir",
            str(tmp_path / "req"),
        ]
    )
    assert code == external.EXIT_USAGE
    assert "--overwrite" in capsys.readouterr().err


def test_parse_response_accepts_fences_prose_jsonl_and_wrapped_objects():
    one = {"request_id": "r-000001", "draft": "a"}
    two = {"request_id": "r-000002", "draft": "b"}
    fenced = "네, 만들었습니다.\n```json\n" + json.dumps([one, two], ensure_ascii=False) + "\n```\n끝"
    assert [x["request_id"] for x in external.parse_response_text(fenced)] == ["r-000001", "r-000002"]
    jsonl = json.dumps(one) + "\n" + json.dumps(two) + "\n"
    assert len(external.parse_response_text(jsonl)) == 2
    assert len(external.parse_response_text(json.dumps({"results": [one, two]}))) == 2
    assert len(external.parse_response_text("앞말 " + json.dumps([one]) + " 뒷말")) == 1
    assert external.parse_response_text("JSON이 없는 답") == []


def test_import_builds_rows_that_pass_the_validator_and_merge_with_claude_validation(tmp_path):
    out = _export(tmp_path)
    eval_csv = tmp_path / "eval_cases.csv"
    eval_csv.write_text(EVAL_CSV, encoding="utf-8")
    answers = _fake_answers(out)
    responses = out / "responses-gpt"
    responses.mkdir()
    # 파일 둘로 나눠 저장하고, 하나는 코드 블록으로 감싼다 (대화창에서 복사한 모양)
    (responses / "batch-01.json").write_text(json.dumps(answers[:5], ensure_ascii=False), encoding="utf-8")
    (responses / "batch-02.md").write_text(
        "```json\n" + json.dumps(answers[5:], ensure_ascii=False) + "\n```", encoding="utf-8"
    )

    code = external.main(
        ["import", "--manifest", str(out / "manifest.json"), "--tag", "gpt", "--model", "test-model"]
        + ["--eval-cases", str(eval_csv)]
    )
    assert code == 0
    data = out / "external-gpt-seed7.jsonl"
    rows = [json.loads(line) for line in data.read_text(encoding="utf-8").splitlines()]
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    assert len(rows) == manifest["pairs_planned"]
    assert {r["source"] for r in rows} == {"external-gpt"}
    assert {r["split"] for r in rows} == {"test"}
    assert all(r["group_id"].startswith("xgpt-") for r in rows)
    meta = json.loads((out / "external-gpt-seed7.jsonl.meta.json").read_text(encoding="utf-8"))
    assert meta["model"] == "test-model" and meta["missing"] == []
    assert validate.main([str(data), "--eval-cases", str(eval_csv)]) == 0

    # 문턱은 Claude 쪽 검증 묶음에서, 시험은 다른 모델 쪽에서: 합친 파일이 검사기를 통과해야 한다
    claude = tmp_path / "claude.jsonl"
    assert (
        cli.main(
            ["--provider", "fake", "--groups", "200", "--seed", "7", "--config", str(CONFIG)]
            + ["--out", str(claude), "--eval-cases", str(eval_csv)]
        )
        == 0
    )
    merged = tmp_path / "merged.jsonl"
    assert (
        merge_data.main(
            ["--take", f"{claude}:validation", "--take", f"{data}:test", "--out", str(merged)]
            + ["--eval-cases", str(eval_csv)]
        )
        == 0
    )


def test_import_reports_missing_answers_and_rejects_wrong_labels(tmp_path, capsys):
    out = _export(tmp_path)
    answers = _fake_answers(out)
    answers[0]["corrupted"][0]["labels"] = dict.fromkeys(answers[0]["corrupted"][0]["labels"], False)
    responses = out / "responses-gemini"
    responses.mkdir()
    (responses / "a.json").write_text(json.dumps(answers[:-1], ensure_ascii=False), encoding="utf-8")
    code = external.main(
        ["import", "--manifest", str(out / "manifest.json"), "--tag", "gemini", "--model", "m"]
        + ["--eval-cases", str(tmp_path / "none.csv")]
    )
    assert code == 0
    meta = json.loads((out / "external-gemini-seed7.jsonl.meta.json").read_text(encoding="utf-8"))
    assert len(meta["missing"]) == 1
    assert meta["pairs_rejected"] >= 1
    assert "답이 없는 요청 1개" in capsys.readouterr().out


def test_import_refuses_a_bad_tag_or_a_changed_prompt(tmp_path, capsys):
    out = _export(tmp_path)
    (out / "responses-gpt").mkdir()
    bad = external.main(
        ["import", "--manifest", str(out / "manifest.json"), "--tag", "GPT-5", "--model", "m"]
    )
    assert bad == external.EXIT_USAGE
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    manifest["prompt_digest"] = "0" * 16
    (out / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    code = external.main(["import", "--manifest", str(out / "manifest.json"), "--tag", "gpt", "--model", "m"])
    assert code == external.EXIT_USAGE
    assert "다시 export" in capsys.readouterr().err
