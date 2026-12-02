"""파일 프로바이더: 다른 곳에서 받아 온 응답을 읽어 묶음을 만든다. 모델을 부르지 않는다.

다른 회사 모델로 만든 시험 쌍을 같은 계획·같은 검사로 받아들이는 길이다. 요청은
`python -m data.generate.external export`가 쓰고, 응답은 사용자가 이 저장소 밖에서 받아 온다
(이 저장소에는 다른 회사 SDK를 부르는 코드를 두지 않는다). 지침: docs/guides/external-datagen-guide.md

응답 파일(JSONL) 한 줄의 모양:

    {"group_id": "syn2-000123", "model": "<모델 이름>", "output": {"draft": …, "faithful": …,
     "restyled": … 또는 null, "corrupted": [{"slot": 1, "subtype": …, "rewritten": …, "labels": {…}}]}}

- `output`은 객체나, 그 객체를 담은 JSON 문자열이다. 문자열이면 앞뒤의 ```json 울타리를 떼고 읽는다.
- `usage`(정수 값만)는 있으면 사용량에 더한다.
- 같은 `group_id`가 두 번 나오면 파일 오류다. 어느 쪽이 맞는지 모르기 때문이다.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from ..plan import GroupSpec
from ..schema import GenerationError, GenerationResult, group_output_from_mapping

_FENCE = re.compile(r"^```[a-zA-Z]*\n?|\n?```$")


class ResponseFileError(ValueError):
    """응답 파일 자체를 읽을 수 없는 경우. 묶음 하나의 실패(GenerationError)와 다르다."""


def parse_output(value: Any) -> Any:
    """`output` 칸을 dict로. 문자열이면 울타리를 떼고 JSON으로 읽는다. 못 읽으면 GenerationError."""
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        text = _FENCE.sub("", value.strip()).strip()
        try:
            return json.loads(text)
        except json.JSONDecodeError as exc:
            raise GenerationError(f"응답의 output을 JSON으로 읽을 수 없습니다: {exc.msg}") from exc
    raise GenerationError(f"응답의 output이 객체도 문자열도 아닙니다: {type(value).__name__}")


def read_responses(path: Path) -> dict[str, dict[str, Any]]:
    """group_id → 응답 한 줄. 줄 자체가 깨졌거나 group_id가 겹치면 ResponseFileError."""
    responses: dict[str, dict[str, Any]] = {}
    with Path(path).open(encoding="utf-8-sig") as f:
        for number, line in enumerate(f, start=1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ResponseFileError(f"{number}번째 줄을 JSON으로 읽을 수 없습니다: {exc.msg}") from exc
            if not isinstance(row, dict) or not isinstance(row.get("group_id"), str):
                raise ResponseFileError(f"{number}번째 줄에 group_id가 없습니다")
            if "output" not in row:
                raise ResponseFileError(f"{number}번째 줄({row['group_id']})에 output이 없습니다")
            if row["group_id"] in responses:
                raise ResponseFileError(f"group_id가 두 번 나옵니다: {row['group_id']} ({number}번째 줄)")
            responses[row["group_id"]] = row
    return responses


class FileProvider:
    name = "file"

    def __init__(self, *, responses: Path | str, model_version: str = "external") -> None:
        self._responses = read_responses(Path(responses))
        models = sorted({str(r["model"]) for r in self._responses.values() if r.get("model")})
        # 파일 안의 모델 이름이 하나면 그것을 기록한다. 섞여 있으면 모두 적는다.
        self.model_version = ",".join(models) if models else model_version
        self.calls = 0

    @property
    def group_ids(self) -> frozenset[str]:
        return frozenset(self._responses)

    def generate(self, spec: GroupSpec, *, system: str, user: str) -> GenerationResult:
        self.calls += 1
        row = self._responses.get(spec.group_id)
        if row is None:
            raise GenerationError("응답 파일에 이 묶음이 없습니다")
        usage = {k: v for k, v in (row.get("usage") or {}).items() if isinstance(v, int)}
        return GenerationResult(
            output=group_output_from_mapping(parse_output(row["output"])),
            model_version=str(row.get("model") or self.model_version),
            usage=usage,
        )
