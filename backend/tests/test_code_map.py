"""코드 정리 페이지 검사(`scripts/code_map.py`) — 표의 줄 번호가 심볼 정의와 맞는지.

임시 폴더의 파일로 보고, 마지막 테스트만 이 저장소의 `docs/guides/code-map.md`를 본다.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "code_map.py"


def _load():  # noqa: ANN202
    if not SCRIPT.is_file():
        pytest.skip("scripts/code_map.py가 없는 설치입니다 (backend만 복사한 이미지).")
    spec = importlib.util.spec_from_file_location("pz_code_map", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclass가 모듈을 찾는다
    spec.loader.exec_module(module)
    return module


code_map = _load()

SOURCE = """\
import functools


def top():
    return 1


class Box:
    @functools.cache
    def get(self):
        return 2
"""

HEAD = "| 발표 페이지 | 파일명 | 실행 라인 | 설명 |\n|---|---|---|---|\n"


def _row(path: str, lines: str) -> str:
    return f"| 1 표지 | `{path}` | {lines} | 설명 |\n"


def test_matching_rows_pass(tmp_path: Path) -> None:
    (tmp_path / "m.py").write_text(SOURCE, encoding="utf-8")
    (tmp_path / "v.js").write_text("", encoding="utf-8")
    doc = HEAD + _row("m.py", "`top` 4–5") + _row("m.py", "`Box.get` 9–11") + _row("v.js", "—")
    text, problems, checked = code_map.process(doc, tmp_path, fix=False)
    assert problems == []
    assert (text, checked) == (doc, 3)


def test_shifted_lines_are_reported_then_fixed(tmp_path: Path) -> None:
    (tmp_path / "m.py").write_text(SOURCE, encoding="utf-8")
    doc = HEAD + _row("m.py", "`Box.get` 1–2") + _row("m.py", "`top` 0–0")
    _, problems, _ = code_map.process(doc, tmp_path, fix=False)
    assert [p.line_no for p in problems] == [3, 4]
    fixed, problems, _ = code_map.process(doc, tmp_path, fix=True)
    assert problems == []
    assert "`Box.get` 9–11" in fixed  # 데코레이터 줄부터 센다
    assert "`top` 4–5" in fixed


def test_missing_file_symbol_and_bad_cell(tmp_path: Path) -> None:
    (tmp_path / "m.py").write_text(SOURCE, encoding="utf-8")
    (tmp_path / "v.js").write_text("", encoding="utf-8")
    doc = (
        HEAD
        + _row("gone.py", "`top` 1–2")
        + _row("m.py", "`Box.put` 1–2")
        + _row("m.py", "줄 4")
        + _row("v.js", "`mount` 1–2")
    )
    _, problems, _ = code_map.process(doc, tmp_path, fix=True)
    messages = [p.message for p in problems]
    assert len(messages) == 4
    assert "파일이 없습니다" in messages[0]
    assert "Box.put" in messages[1]
    assert "읽지 못했습니다" in messages[2]
    assert "파이썬 파일이 아니라" in messages[3]


def test_this_repository_code_map_is_current() -> None:
    """코드를 고쳐 줄이 밀리면 여기서 걸린다 → `python3 scripts/code_map.py --fix`."""
    doc = ROOT / "docs" / "guides" / "code-map.md"
    if not doc.is_file():
        pytest.skip("docs/가 없는 설치입니다 (backend만 복사한 이미지).")
    _, problems, checked = code_map.process(doc.read_text(encoding="utf-8"), ROOT, fix=False)
    assert checked > 0
    assert problems == [], "\n".join(p.message for p in problems)
