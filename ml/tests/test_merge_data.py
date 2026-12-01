"""판정 데이터 합치기(merge_data.py) 시험. 가짜 프로바이더로 만든 파일만 쓴다. 모델 호출 없음.

.venv/Scripts/python.exe -m pytest ml/tests/test_merge_data.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # ml/

import merge_data as md  # noqa: E402
from data.generate import cli, paths  # noqa: E402


def read_rows(path):
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line]


def write_rows(path, rows):
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")


@pytest.fixture
def two_files(tmp_path):
    """같은 계획(v2·v3)으로 만든 가짜 파일 둘. 초안 번호는 같고 이름표(fake2·fake3)만 다르다."""
    eval_csv = tmp_path / "eval_cases.csv"
    eval_csv.write_text(
        "case_id,relation,original_text\nE001,팀장,평가 사례의 원문입니다.\n", encoding="utf-8"
    )
    out = {}
    for name in ("datagen-v2", "datagen-v3"):
        out[name] = tmp_path / f"{name}.jsonl"
        config = paths.CONFIGS_DIR / f"{name}.json"
        argv = ["--provider", "fake", "--config", config, "--groups", 120, "--out", out[name]]
        assert cli.main([str(a) for a in [*argv, "--eval-cases", eval_csv]]) == 0
    return out["datagen-v3"], out["datagen-v2"]


def run(*args):
    return md.main([str(a) for a in args])


def test_parse_take_keeps_windows_drive_letters():
    take = md.parse_take("C:/data/a.jsonl:validation,test")
    assert take.path == Path("C:/data/a.jsonl") and take.splits == ("validation", "test")
    for bad in ("a.jsonl", "a.jsonl:", ":train", "a.jsonl:dev"):
        with pytest.raises(ValueError):
            md.parse_take(bad)


def test_merge_takes_train_from_one_file_and_eval_from_the_other(tmp_path, two_files):
    train_file, eval_file = two_files
    out = tmp_path / "merged.jsonl"
    code = run("--take", f"{train_file}:train", "--take", f"{eval_file}:validation,test", "--out", out,
               "--no-eval-check")  # fmt: skip
    assert code == 0
    rows = read_rows(out)
    by_split = {name: [r for r in rows if r["split"] == name] for name in ("train", "validation", "test")}
    assert {r["source"] for r in by_split["train"]} == {"fake-v3"}
    assert {r["source"] for r in by_split["validation"] + by_split["test"]} == {"fake-v2"}
    assert len(by_split["train"]) == sum(1 for r in read_rows(train_file) if r["split"] == "train")

    meta = json.loads((tmp_path / "merged.jsonl.meta.json").read_text(encoding="utf-8"))
    assert meta["sha256"] == md.sha256_of(out)
    assert [i["splits"] for i in meta["inputs"]] == [["train"], ["validation", "test"]]
    assert meta["rows"]["train"] == len(by_split["train"])

    assert run("--take", f"{train_file}:train", "--out", out, "--no-eval-check") == 2  # 덮어쓰지 않는다


def test_merge_refuses_a_split_taken_twice_or_missing(tmp_path, two_files, capsys):
    train_file, eval_file = two_files
    out = tmp_path / "merged.jsonl"
    assert run("--take", f"{train_file}:train", "--take", f"{eval_file}:train", "--out", out,
               "--no-eval-check") == 1  # fmt: skip
    assert "두 파일" in capsys.readouterr().err and not out.exists()

    only_train = tmp_path / "only-train.jsonl"
    write_rows(only_train, [r for r in read_rows(train_file) if r["split"] == "train"])
    assert run("--take", f"{only_train}:test", "--out", out, "--no-eval-check") == 1
    assert "줄이 없습니다" in capsys.readouterr().err and not out.exists()


def test_merge_writes_nothing_when_a_draft_is_on_both_sides(tmp_path, two_files, capsys):
    """학습 파일의 초안이 평가 쪽에도 있으면(이름표만 다른 같은 초안) 검사기가 막는다."""
    train_file, _ = two_files
    leaked = tmp_path / "leaked.jsonl"
    rows = []
    for r in read_rows(train_file):
        if r["split"] == "train":
            group = r["group_id"].replace("fake3", "copy")
            pair = r["pair_id"].replace("fake3", "copy")
            rows.append({**r, "group_id": group, "pair_id": pair, "split": "test"})
    write_rows(leaked, rows)
    out = tmp_path / "merged.jsonl"
    assert (
        run("--take", f"{train_file}:train", "--take", f"{leaked}:test", "--out", out, "--no-eval-check") == 1
    )
    assert "검사 실패" in capsys.readouterr().out and not out.exists()
