"""생성 프로바이더. 둘 다 `generate(spec, *, system, user) -> GenerationResult` 하나만 가진다.

- `fake` — 모델을 부르지 않는다. 내장 틀로 모양이 맞는 줄을 만든다. 파이프라인 점검용이지 학습용이 아니다.
- `anthropic` — Claude 구조화 출력. SDK는 프로바이더를 만들 때에야 불러온다.
- `file` — 다른 곳에서 받아 온 응답 파일(JSONL)을 읽는다. 모델을 부르지 않는다(`file_provider.py`).
"""

from __future__ import annotations

from typing import Any, Protocol

from ..plan import GroupSpec
from ..schema import GenerationResult

PROVIDER_NAMES: tuple[str, ...] = ("fake", "anthropic", "file")


class Provider(Protocol):
    name: str
    model_version: str

    def generate(self, spec: GroupSpec, *, system: str, user: str) -> GenerationResult: ...


def make_provider(name: str, *, settings: dict[str, Any] | None = None) -> Provider:
    """`settings`: anthropic은 model, effort, max_tokens, timeout_seconds, max_retries · file은 responses."""
    if name == "fake":
        from .fake import FakeProvider

        return FakeProvider()
    if name == "anthropic":
        from .anthropic_provider import AnthropicProvider

        return AnthropicProvider(**(settings or {}))
    if name == "file":
        from .file_provider import FileProvider

        return FileProvider(**(settings or {}))
    raise ValueError(f"모르는 프로바이더: {name}")
