"""Claude 프로바이더 (anthropic SDK, 구조화 출력).

호출 모양은 backend/app/ai/providers/anthropic_provider.py와 같다.

- `client.messages.parse(..., output_format=<pydantic 모델>)`로 스키마가 보장된 JSON을 받는다.
- 모델 이름과 effort에는 기본값이 없다. CLI 인자나 설정 파일에서만 온다.
- 시스템 프롬프트는 호출마다 같아서 `cache_control`을 붙인다.
- `anthropic`과 `pydantic`은 여기서만, 쓸 때에야 불러온다. 테스트는 `client`에 가짜를 넣는다.
- 키는 SDK가 환경 변수(ANTHROPIC_API_KEY)에서 읽는다. 이 코드는 `.env`를 읽지 않는다.
"""

from __future__ import annotations

from functools import cache
from typing import Any

from ..plan import GroupSpec
from ..schema import GenerationError, GenerationResult, group_output_from_mapping


@cache
def output_model() -> type:
    """구조화 출력의 모양. 필드 이름은 schema.GroupOutput과 같다."""
    from pydantic import BaseModel, Field

    class Labels(BaseModel):
        fact_changed: bool
        negation_flipped: bool
        commitment_changed: bool
        fact_added: bool

    class Corrupted(BaseModel):
        slot: int = Field(description="요청의 [망가뜨릴 것] 번호")
        subtype: str = Field(description="요청이 준 subtype 그대로")
        rewritten: str = Field(description="지정된 한 군데만 뜻이 달라진 문장")
        labels: Labels = Field(description="이 문장이 실제로 해당하는 라벨")

    class DatagenGroup(BaseModel):
        draft: str = Field(description="사용자가 쓴 초안")
        faithful: str = Field(description="뜻을 그대로 둔 채 고친 문장")
        restyled: str | None = Field(description="많이 달라졌는데 뜻은 같은 문장. 요청에 없으면 null")
        corrupted: list[Corrupted]

    return DatagenGroup


class AnthropicProvider:
    name = "anthropic"

    def __init__(
        self,
        *,
        model: str,
        effort: str,
        max_tokens: int,
        timeout_seconds: float = 120.0,
        max_retries: int = 2,
        client: Any = None,
    ) -> None:
        if not model:
            raise ValueError("모델 이름이 없습니다 (--model 또는 설정 파일의 anthropic.model)")
        self._api_errors: tuple[type[BaseException], ...] = ()
        if client is None:
            import anthropic

            client = anthropic.Anthropic(timeout=timeout_seconds, max_retries=max_retries)
            self._api_errors = (anthropic.APIError,)
        self._client = client
        self._model = model
        self._effort = effort
        self._max_tokens = max_tokens
        self.model_version = model
        self.calls = 0

    def generate(self, spec: GroupSpec, *, system: str, user: str) -> GenerationResult:
        self.calls += 1
        try:
            response = self._client.messages.parse(
                model=self._model,
                max_tokens=self._max_tokens,
                system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
                messages=[{"role": "user", "content": user}],
                output_format=output_model(),
                output_config={"effort": self._effort},
            )
        except self._api_errors as exc:
            status = getattr(exc, "status_code", None)
            raise GenerationError(f"모델 호출 실패: {type(exc).__name__} status={status}") from exc
        except ValueError as exc:
            # 출력이 길이 한도에서 잘리면 SDK가 응답을 돌려주기 전에 JSON 해석에서 실패한다
            # (pydantic ValidationError는 ValueError). stop_reason을 볼 기회가 없다.
            # 예외 문장에는 모델 출력이 섞이므로 종류만 남긴다.
            raise GenerationError(f"모델 출력을 해석할 수 없습니다: {type(exc).__name__}") from exc

        if response.stop_reason == "refusal":
            raise GenerationError("모델이 요청을 거절했습니다")
        if response.stop_reason == "max_tokens":
            raise GenerationError("모델 출력이 길이 한도에서 잘렸습니다")
        if response.parsed_output is None:
            raise GenerationError("모델 출력을 스키마로 해석할 수 없습니다")

        usage = response.usage
        return GenerationResult(
            output=group_output_from_mapping(response.parsed_output),
            model_version=getattr(response, "model", None) or self._model,
            usage={
                "input_tokens": usage.input_tokens or 0,
                "output_tokens": usage.output_tokens or 0,
                "cache_read_input_tokens": getattr(usage, "cache_read_input_tokens", 0) or 0,
                "cache_creation_input_tokens": getattr(usage, "cache_creation_input_tokens", 0) or 0,
            },
        )
