"""프롬프트 조립. 글은 코드가 아니라 `prompts/<버전>/`에 있다.

- `system.md` — 라벨 규칙과 망가뜨리는 종류. 호출마다 같아서 캐시된다.
- `user.md` — 호출마다 바뀌는 값의 자리(`{relation}` 등).
- `terms.json` — 계획의 값(말투·요소 이름)을 사람 말로 옮기는 표.

버전을 올릴 때는 폴더를 복사해 새 이름으로 만든다.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .plan import GroupSpec
from .taxonomy import LABELS

PROMPTS_DIR = Path(__file__).resolve().parent / "prompts"


@dataclass(frozen=True)
class PromptSet:
    version: str
    system: str
    user_template: str
    terms: dict[str, Any]
    digest: str  # 세 파일 내용의 해시. 이어 만들 때 같은 프롬프트인지 본다


def load_prompts(version: str, *, root: Path = PROMPTS_DIR) -> PromptSet:
    folder = root / version
    if not folder.is_dir():
        raise FileNotFoundError(f"프롬프트 폴더가 없습니다: {folder}")
    system = (folder / "system.md").read_text(encoding="utf-8").strip()
    user = (folder / "user.md").read_text(encoding="utf-8").strip()
    terms_text = (folder / "terms.json").read_text(encoding="utf-8")
    digest = hashlib.sha256("\x00".join([system, user, terms_text]).encode("utf-8")).hexdigest()[:16]
    return PromptSet(version, system, user, json.loads(terms_text), digest)


def render_user(spec: GroupSpec, prompts: PromptSet) -> str:
    terms = prompts.terms
    sc = spec.scenario

    lines = [f"- {terms['features'][name]}" for name in spec.features]
    if spec.promise_deadline is not None:
        lines.append(f"- {terms['promise_deadline'][str(spec.promise_deadline).lower()]}")
    features_block = "\n".join(lines) if lines else terms["no_features"]

    corruption_lines = []
    for c in spec.corruptions:
        target = terms["target_note"].format(value=terms["value_names"][c.target]) if c.target else ""
        corruption_lines.append(
            terms["corruption_line"].format(
                slot=c.slot,
                subtype=c.subtype,
                labels=", ".join(name for name in LABELS if c.labels[name]),
                target=target,
                minimal=terms["minimal_note"] if c.minimal_edit else "",
            )
        )

    return prompts.user_template.format(
        relation=sc.relation,
        address=sc.address or terms["address_none"],
        situation=sc.situation,
        intent=sc.intent,
        register_from=terms["registers"][sc.register_from],
        register_to=terms["registers"][sc.register_to],
        length_hint=sc.length_hint,
        style_hint=sc.style_hint,
        features_block=features_block,
        restyled_block=terms["restyled"][str(spec.restyled_normal).lower()],
        corruptions_block="\n".join(corruption_lines),
    )
