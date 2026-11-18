"""그래프의 말투 층 다시 만들기: 한 사용자의 상대마다 층을 지금의 설정·메시지로 통째로 다시 쓴다.

언제 쓰나 — 서버가 도중에 죽어 동기화를 놓쳤을 때(설정 저장 뒤의 다시 만들기는 뒤에서 돌다 끊길 수 있다),
층을 처음 켰을 때(이미 있던 상대의 층 채우기), 삭제 응답·로그에 `style_layer: <종류>`가 남았을 때,
`GRAPH_STYLE_LAYER`를 끄기 전에(`--remove`). 층이 무엇인지는 `docs/knowledge-graph.md` 11절.

무엇을 하나
  - 기본: 상대마다 `StyleLayerProjector.rebuild` — 설정(목표)과 내 메시지(관찰)를 읽어 Neo4j의 층을 바꾼다.
    목표도 관찰도 없는 상대는 있던 층을 지운다. 다시 만들지 못하면 낡은 층을 남기지 않고 지운다.
  - `--dry-run`: 계산만 하고 Neo4j에 쓰지 않는다 (요약은 같다).
  - `--remove`: 다시 만들지 않고 층을 지운다. `--contact`에 지워진 상대의 id(UUID)를 주면 그 층만 지운다
    (상대 삭제 때 층 지우기가 실패해 남은 것).
  모델 호출이 없다(비용 없음). 원본은 PostgreSQL이라 몇 번을 돌려도 결과가 같다.
  요약에는 건수만 찍는다 — 호칭·메시지 본문은 찍지 않는다.

사용 예 (저장소 루트, .env의 DATABASE_URL·NEO4J_*):
    .venv/Scripts/python.exe scripts/style_layer.py --user demo --dry-run        # 계산 결과만 본다
    .venv/Scripts/python.exe scripts/style_layer.py --user demo                  # 전부 다시 만든다
    .venv/Scripts/python.exe scripts/style_layer.py --user demo --contact 이서연  # 한 상대만
    .venv/Scripts/python.exe scripts/style_layer.py --user demo --remove         # 층을 지운다
--user 는 username 또는 user_id. 운영 스택에서는 `scripts/ops/run.sh scripts/style_layer.py ...`.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path
from uuid import UUID

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.api.deps import build_state  # noqa: E402
from app.core.config import Settings  # noqa: E402
from app.domain.conversation import exception_kind  # noqa: E402
from app.services.style_sync import StyleLayerSync  # noqa: E402


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="사용자의 말투 층을 전부 다시 만든다 (모델 호출 없음)")
    p.add_argument("--user", required=True, help="username 또는 user_id")
    p.add_argument("--contact", help="이 상대(별칭)만. --remove에서는 지워진 상대의 id(UUID)도 받는다")
    p.add_argument("--dry-run", action="store_true", help="계산 결과만 보여주고 Neo4j에 쓰지 않는다")
    p.add_argument("--remove", action="store_true", help="다시 만들지 않고 층을 지운다")
    return p.parse_args(argv)


async def _resolve_user(state, raw: str) -> str:  # noqa: ANN001
    found = await state.auth.find_user_by_username(raw)
    return str(found[0].id) if found else raw


def summarize(layer) -> str:  # noqa: ANN001 - StyleLayer | None
    """층 하나를 한 줄로 — 건수만 (호칭·본문은 찍지 않는다)."""
    if layer is None or layer.empty:
        return "층 없음 (설정도 내 메시지도 없다)"
    target = f"목표 v{layer.target.version}" if layer.target is not None else "목표 없음"
    trigger = sum(1 for r in layer.registers if r.trigger is not None)
    voice = len(layer.voice.traits) if layer.voice is not None else 0
    linked = "연결됨" if layer.entity_uuid else "없음"
    return (
        f"{target}, 내 메시지 {layer.based_on_messages}건, 말투 구간 {len(layer.speech)}, "
        f"호칭 구간 {len(layer.address)}, 말버릇 {voice}, 차이 {len(layer.gaps)}, "
        f"사건 그래프 상대 {linked}, 계기 {trigger}"
    )


async def process(state, args: argparse.Namespace, out=print) -> int:  # noqa: ANN001
    """상대마다 다시 만들고(또는 지우고) 요약을 찍는다. 0 = 전부 됨, 1 = 일부 실패, 2 = 할 수 없음."""
    if not state.graph_enabled:
        out(".env의 NEO4J_URI가 비어 있어 그래프를 쓰지 않는 설정입니다.")
        return 2
    writes = not args.dry_run and not args.remove
    if writes and state.style_sync is None:
        out(
            "GRAPH_STYLE_LAYER=false라 서버가 층을 맞추지 않습니다 — 지금 만들면 낡은 채 남습니다. "
            "켠 뒤에 돌리세요 (계산만 보려면 --dry-run, 지우려면 --remove)."
        )
        return 2
    from app.graph.style_projector import StyleLayerProjector

    projector = state.style_projector or StyleLayerProjector(
        state.graph_store, state.contacts, state.conversations
    )
    sync = state.style_sync or StyleLayerSync(projector)
    user_id = await _resolve_user(state, args.user)
    contacts = await state.contacts.list(user_id)
    if args.contact:
        chosen = [c for c in contacts if c.alias == args.contact]
        if not chosen and args.remove:
            try:
                orphan = UUID(args.contact)
            except ValueError:
                orphan = None
            if orphan is not None and all(c.id != orphan for c in contacts):
                kind = await sync.remove(user_id, orphan)
                out(f"- (지워진 상대 {orphan}): " + ("층 지움" if kind is None else f"실패 {kind}"))
                return 0 if kind is None else 1
        if not chosen:
            out(f"상대 '{args.contact}'이 없습니다 (사용자 {user_id}).")
            return 2
        contacts = chosen
    if not contacts:
        out(f"사용자 {user_id}에게 상대가 없습니다 (username이면 등록돼 있는지 확인).")
        return 2

    mode = "계산만 (--dry-run)" if args.dry_run else "층 지우기" if args.remove else "다시 만들기"
    out(f"대상: 사용자 {user_id}, 상대 {len(contacts)}명 — {mode}")
    failed = written = 0
    for c in contacts:
        if args.remove and not args.dry_run:
            kind = await sync.remove(user_id, c.id)
            failed += kind is not None
            out(f"- {c.alias}: " + ("층 지움" if kind is None else f"실패 {kind}"))
            continue
        try:
            if args.dry_run:
                layer = await projector.build(user_id, c.id)
            else:
                layer = await projector.rebuild(user_id, c.id)
                written += layer is not None
        except Exception as exc:  # noqa: BLE001 - 한 상대의 실패가 나머지를 막지 않는다
            failed += 1
            kind = exception_kind(exc)  # 종류만 — 문장에는 질의 매개변수가 섞일 수 있다
            if args.dry_run:
                out(f"- {c.alias}: 실패 {kind}")
                continue
            # 다시 만들지 못한 층은 낡았을 수 있다 — 남기지 않는다
            left = await sync.remove(user_id, c.id)
            state_ = "낡은 층은 지웠다" if left is None else f"낡은 층이 남았을 수 있다({left})"
            out(f"- {c.alias}: 실패 {kind} — {state_}")
            continue
        out(f"- {c.alias}: {summarize(layer)}")
    if args.dry_run:
        out("--dry-run: 바꾼 것 없음.")
    elif not args.remove:
        out(f"다시 쓴 층 {written}개, 실패 {failed}건.")
    return 1 if failed else 0


async def run(args: argparse.Namespace) -> int:
    settings = Settings()
    if not settings.database_url:
        print("DATABASE_URL이 비어 있습니다.")
        return 2
    state = build_state(settings)
    try:
        return await process(state, args)
    finally:
        await state.close()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run(parse_args())))
