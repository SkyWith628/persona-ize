"""말투 층 동기화 — 원본(PostgreSQL)이 바뀌면 그 상대의 층을 다시 만들거나 지운다.

`graph/style_projector.py`가 "어떻게 만드는가"를, 이 파일이 "언제 부르고 실패하면 어떻게 하는가"를 맡는다.
그래프가 꺼져 있거나 `GRAPH_STYLE_LAYER=false`면 이 객체를 만들지 않는다(`api/deps.py`) — 쓰는 쪽은
`None`이면 아무 일도 하지 않는다.

부르는 곳
- 가져오기가 메시지를 저장한 뒤: `ImportService._index_job`의 끝 (뒤에서 도는 묶음 생성 태스크 안).
- 그래프 수집이 끝난 뒤: `GraphIngestService.on_graph_changed` (사건 노드가 생겨 계기·SAME_AS가 붙는다).
- 대화방 삭제·화자 제외·화자 역할 고치기: `ImportService` (요청 안에서 — 지운 것이 층에 남으면 안 된다).
- 페르소나 설정 저장·상대 이름 변경: `ContactService` (뒤에서 — `schedule`).
- 상대 삭제: `DeletionService.delete_contact` (층을 지운다). 계정 삭제는 `remove_group`이 함께 지운다.

실패했을 때
- 다시 만들기가 실패하면 **낡은 층을 남기지 않고 지운다**. 층이 없는 것은 안전하고(읽는 쪽이 없는 것으로
  본다), 지운 대화의 호칭·메시지 id가 남은 층은 그렇지 않다.
- 지우기까지 실패하면 예외의 종류(`exception_kind`)만 돌려준다 — 부른 쪽이 삭제 응답의 `graph_error(s)`에
  남긴다. 본래 작업(가져오기·저장·삭제)은 실패시키지 않는다: 이 파일의 메서드는 예외를 올리지 않는다.
- 서버가 죽어 놓친 동기화는 `scripts/style_layer.py`가 메운다(전부 다시 만들기).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterable
from typing import TYPE_CHECKING
from uuid import UUID

from app.core.errors import NotFoundError
from app.domain.conversation import exception_kind

if TYPE_CHECKING:
    from app.graph.style_projector import StyleLayerProjector

log = logging.getLogger(__name__)


class StyleLayerSync:
    def __init__(self, projector: StyleLayerProjector) -> None:
        self._projector = projector
        self._tasks: set[asyncio.Task[str | None]] = set()  # `schedule`로 띄운 다시 만들기

    @property
    def projector(self) -> StyleLayerProjector:
        return self._projector

    async def refresh(self, user_id: str, contact_id: UUID) -> str | None:
        """이 상대의 층을 지금의 설정·메시지로 다시 만든다. 못 만들면 지운다.

        돌려주는 값: 층이 맞는 상태(새로 썼거나 없음)면 None, 낡은 층이 남았을 수 있으면 예외의 종류.
        상대가 이미 지워졌으면 층도 지운다.
        """
        try:
            await self._projector.rebuild(user_id, contact_id)
            return None
        except NotFoundError:
            pass  # 상대가 없다 — 층도 없어야 한다
        except Exception as exc:  # noqa: BLE001 - 동기화 실패가 본래 작업을 막지 않는다
            log.warning(
                "style layer rebuild failed user=%s contact=%s: %s — removing the layer",
                user_id,
                contact_id,
                exception_kind(exc),
            )
        return await self.remove(user_id, contact_id)

    async def remove(self, user_id: str, contact_id: UUID) -> str | None:
        """이 상대의 층을 지운다. 지웠으면(또는 없었으면) None, 실패하면 예외의 종류."""
        try:
            await self._projector.remove(user_id, contact_id)
        except Exception as exc:  # noqa: BLE001 - 종류만 남긴다 (문장에 질의 매개변수가 섞인다)
            kind = exception_kind(exc)
            log.warning("style layer removal failed user=%s contact=%s: %s", user_id, contact_id, kind)
            return kind
        return None

    async def refresh_many(self, user_id: str, contact_ids: Iterable[UUID]) -> None:
        """여러 상대를 차례로 다시 만든다 (그래프 수집이 끝난 뒤 — 수집은 사용자 단위다)."""
        for contact_id in sorted(set(contact_ids), key=str):
            await self.refresh(user_id, contact_id)

    def schedule(self, user_id: str, contact_id: UUID) -> None:
        """다시 만들기를 뒤에서 돌린다 (설정 저장·이름 변경 — 요청이 Neo4j를 기다리지 않게).

        같은 상대의 다시 만들기는 투영기의 잠금으로 차례대로 돌고, 각자 잠금을 잡은 뒤에 원본을 읽으므로
        마지막에 도는 것이 가장 새 상태를 쓴다. 종료 때 끊기면 그 변경은 층에 반영되지 않은 채 남는다 —
        다음 변경이나 `scripts/style_layer.py`가 메운다 (층은 낡을 뿐, 지운 것이 남는 경로는 아니다).
        """
        task = asyncio.create_task(self.refresh(user_id, contact_id), name=f"style-layer-{contact_id}")
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    @property
    def background_tasks(self) -> set[asyncio.Task]:
        """`schedule`로 띄운 태스크 (종료 때 기다리는 쪽이 본다)."""
        return self._tasks

    async def wait_tasks(self) -> None:
        """테스트용: `schedule`로 띄운 다시 만들기를 끝까지 기다린다."""
        while self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)
            await asyncio.sleep(0)  # 끝난 태스크의 정리 콜백(discard)이 돌 차례를 준다
