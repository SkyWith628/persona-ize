"""생성 프로바이더. 둘 다 `generate(spec, *, system, user) -> GenerationResult` 하나만 가진다.

- `fake` — 모델을 부르지 않는다. 내장 틀로 모양이 맞는 줄을 만든다. 파이프라인 점검용이지 학습용이 아니다.
- `anthropic` — Claude 구조화 출력. SDK는 프로바이더를 만들 때에야 불러온다.
"""

from __future__ import annotations

from typing import Any, Protocol

from ..plan import GroupSpec
from ..schema import GenerationResult

PROVIDER_NAMES: tuple[str, ...] = ("fake", "anthropic")


class Provider(Protocol):
    name: str
    model_version: str

    def generate(self, spec: GroupSpec, *, system: str, user: str) -> GenerationResult: ...


def make_provider(name: str, *, settings: dict[str, Any] | None = None) -> Provider:
    """`settings`는 anthropic에만 쓴다: model, effort, max_tokens, timeout_seconds, max_retries."""
    if name == "fake":
        from .fake import FakeProvider

        return FakeProvider()
    if name == "anthropic":
        from .anthropic_provider import AnthropicProvider

        return AnthropicProvider(**(settings or {}))
    raise ValueError(f"모르는 프로바이더: {name}")
