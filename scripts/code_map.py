"""코드 정리 페이지(`docs/guides/code-map.md`)의 줄 번호를 코드와 맞춘다. 표준 라이브러리만 쓴다.

표의 한 줄은 `| 발표 페이지 | 파일명 | 실행 라인 | 설명 |`이다. 실행 라인 칸이 `` `심볼` 12–40 `` 꼴이면
파이썬 파일에서 그 심볼(`함수`, `클래스`, `클래스.메서드`)의 정의 첫 줄(데코레이터 포함)과
끝 줄을 찾아 견준다.
줄 번호 없이 `` `심볼` ``만 적거나 `—`(줄 없음, 폴더·md·js 파일)이면 파일이 있는지만 본다.

    python3 scripts/code_map.py            # 검사만. 어긋나면 1로 끝난다
    python3 scripts/code_map.py --fix      # 심볼 정의를 따라 줄 번호를 다시 적는다

코드를 고친 뒤 줄 번호가 밀리면 `--fix`를 돌린다. 심볼 이름이 바뀌거나 지워진 것은 고치지 못하고
오류로 남긴다.
"""

from __future__ import annotations

import argparse
import ast
import re
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DOC = ROOT / "docs" / "guides" / "code-map.md"

PATH_CELL = re.compile(r"^`([^`]+)`$")
LINES_CELL = re.compile(r"^`(?P<symbol>[A-Za-z_][\w.]*)`(?:\s+(?P<start>\d+)[–-](?P<end>\d+))?$")


@dataclass
class Problem:
    line_no: int
    message: str


def find_symbol(tree: ast.Module, qualname: str) -> tuple[int, int] | None:
    """`클래스.메서드` 같은 이름의 정의 범위(데코레이터 포함 첫 줄, 끝 줄)."""
    body: list[ast.stmt] = tree.body
    node: ast.AST | None = None
    for part in qualname.split("."):
        node = next(
            (
                n
                for n in body
                if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef) and n.name == part
            ),
            None,
        )
        if node is None:
            return None
        body = getattr(node, "body", [])
    assert isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef)
    start = min([node.lineno, *(d.lineno for d in node.decorator_list)])
    return start, node.end_lineno or node.lineno


def split_row(line: str) -> list[str] | None:
    if not line.startswith("|") or not line.rstrip().endswith("|"):
        return None
    cells = [c.strip() for c in line.strip()[1:-1].split("|")]
    return cells if len(cells) == 4 else None


def process(text: str, root: Path, fix: bool) -> tuple[str, list[Problem], int]:
    """문서 글을 읽어 (고친 글, 문제 목록, 확인한 줄 수)를 돌려준다."""
    out: list[str] = []
    problems: list[Problem] = []
    checked = 0
    trees: dict[Path, ast.Module] = {}
    for i, line in enumerate(text.splitlines(keepends=True), start=1):
        cells = split_row(line.rstrip("\n"))
        path_match = PATH_CELL.match(cells[1]) if cells else None
        if cells is None or path_match is None:
            out.append(line)
            continue
        checked += 1
        rel = path_match.group(1)
        path = root / rel
        if not path.exists():
            problems.append(Problem(i, f"파일이 없습니다: {rel}"))
            out.append(line)
            continue
        lines_cell = cells[2]
        m = LINES_CELL.match(lines_cell)
        if lines_cell in ("—", "-", ""):
            out.append(line)
            continue
        if m is None:
            problems.append(Problem(i, f"실행 라인 칸을 읽지 못했습니다: {lines_cell!r}"))
            out.append(line)
            continue
        if path.suffix != ".py":
            if m.group("start"):
                problems.append(Problem(i, f"파이썬 파일이 아니라 줄 번호를 확인할 수 없습니다: {rel}"))
            out.append(line)
            continue
        if path not in trees:
            trees[path] = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        found = find_symbol(trees[path], m.group("symbol"))
        if found is None:
            problems.append(Problem(i, f"{rel}에 `{m.group('symbol')}`이(가) 없습니다"))
            out.append(line)
            continue
        want = f"`{m.group('symbol')}` {found[0]}–{found[1]}"
        if lines_cell != want:
            if fix:
                cells[2] = want
                line = "| " + " | ".join(cells) + " |\n"
            else:
                problems.append(Problem(i, f"{rel}: 적힌 값 {lines_cell!r}, 실제 {want!r}"))
        out.append(line)
    return "".join(out), problems, checked


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--doc", type=Path, default=DEFAULT_DOC)
    p.add_argument("--fix", action="store_true", help="줄 번호를 심볼 정의에 맞춰 다시 적는다")
    args = p.parse_args(argv)
    text = args.doc.read_text(encoding="utf-8")
    new_text, problems, checked = process(text, ROOT, args.fix)
    if args.fix and new_text != text:
        args.doc.write_text(new_text, encoding="utf-8")
        print(f"줄 번호를 고쳤습니다: {args.doc.relative_to(ROOT)}")
    for prob in problems:
        print(f"{args.doc.name}:{prob.line_no}: {prob.message}", file=sys.stderr)
    if problems:
        return 1
    print(f"코드 정리 페이지 확인 — {checked}줄, 문제 없음")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
