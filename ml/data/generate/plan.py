"""생성 계획: 설정(상황 격자)과 시드에서 "몇 번째 호출이 무엇을 만드는가"를 정한다.

- 호출 하나 = 묶음 하나 = 초안 1 + 충실히 고친 문장 1(정상) + 망가뜨린 문장 3~4
  (+ 일부 묶음에는 "많이 달라졌는데 정상"인 문장 1).
- 같은 시드면 앞쪽 묶음은 `--groups`를 늘려도 그대로다. 500쌍으로 시작해 2천, 1만으로 늘릴 때
  이미 만든 묶음을 다시 만들지 않는다.
- 상황 틀은 묶음(train/validation/test)끼리 겹치지 않게 먼저 나눈다 (설계서 "묶음 나누기").
- 종류별 건수는 묶음 안에서 맞춘다. 가장 적게 나온 종류부터 고른다.
- 묶음마다 구성을 달리할 수 있다(`group.by_split`). 오탐률을 재는 검증·시험 묶음은 정상 쌍이 많아야
  해서, 초안마다 정상 2 + 위반 1처럼 정상 쌍 위주로 만든다 (설계서 "시험 A").

모델을 부르지 않는다. 난수는 `random.Random(문자열)`만 쓴다.
"""

from __future__ import annotations

import hashlib
import json
import math
import random
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .taxonomy import FEATURES, LABELS, SUBTYPE_BY_KEY, SUBTYPES, VALUE_FEATURES, conflicts, labels_for

SPLIT_NAMES: tuple[str, ...] = ("train", "validation", "test")
# group.by_split.<묶음>에서 바꿀 수 있는 값. 나머지는 group의 값을 그대로 쓴다
GROUP_OVERRIDE_KEYS: tuple[str, ...] = (
    "corruptions_per_group",
    "restyled_normal_rate",
    "minimal_edit_rate",
    "promise_deadline_rate",
)


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class Scenario:
    template_id: str
    situation: str
    relation: str
    address: str  # 설정된 호칭. 없으면 빈 문자열
    intent: str
    register_from: str
    register_to: str
    length_hint: str = ""  # 초안 길이·버릇. 호출마다 초안이 비슷해지지 않게 하는 값이고 줄에는 안 남긴다
    style_hint: str = ""


@dataclass(frozen=True)
class CorruptionSpec:
    slot: int  # 1부터. pair_id의 c<slot>
    subtype: str
    labels: dict[str, bool]  # 기대하는 정답. 모델이 다르게 답하면 그 쌍은 버린다
    minimal_edit: bool  # 거의 같은데 위반: 원문에서 그 한 곳만 바꾼다
    target: str | None = None  # value_dropped가 뺄 값의 종류


@dataclass(frozen=True)
class GroupSpec:
    index: int
    group_id: str
    split: str
    scenario: Scenario
    features: tuple[str, ...]  # 초안에 들어 있어야 하는 요소
    promise_deadline: bool | None  # 약속 문장에 기한이 붙는가. None이면 정하지 않는다
    restyled_normal: bool  # 많이 달라졌는데 정상인 쌍을 하나 더 만든다
    corruptions: tuple[CorruptionSpec, ...]

    @property
    def pair_count(self) -> int:
        return 1 + int(self.restyled_normal) + len(self.corruptions)


@dataclass(frozen=True)
class Plan:
    groups: tuple[GroupSpec, ...]
    template_split: dict[str, str]  # 상황 틀 id → 묶음
    ratios: dict[str, float]
    seed: int


# ---------------------------------------------------------------- 설정
def load_config(path: Path) -> dict[str, Any]:
    config = json.loads(Path(path).read_text(encoding="utf-8"))
    check_config(config)
    return config


def config_digest(config: dict[str, Any]) -> str:
    """이어 만들 때 같은 설정인지 보는 값. 모델 호출 설정(anthropic)은 계획과 무관하므로 뺀다."""
    relevant = {k: v for k, v in config.items() if k != "anthropic"}
    blob = json.dumps(relevant, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()[:16]


def check_config(config: dict[str, Any]) -> None:
    registers = config.get("registers") or []
    if len(registers) < 2:
        raise ConfigError("registers는 둘 이상이어야 합니다 (바꿀 말투가 있어야 한다)")
    relations = config.get("relations") or {}
    for name, rel in relations.items():
        if not rel.get("registers_to") or set(rel["registers_to"]) - set(registers):
            raise ConfigError(f"relations[{name}].registers_to가 비었거나 registers에 없는 값입니다")
    templates = config.get("templates") or []
    ids = [t["id"] for t in templates]
    if len(ids) != len(set(ids)):
        raise ConfigError("templates의 id가 겹칩니다")
    for t in templates:
        if not t.get("situation") or not t.get("relations") or not t.get("intents"):
            raise ConfigError(f"templates[{t['id']}]에 situation·relations·intents가 있어야 합니다")
        if set(t["relations"]) - set(relations):
            raise ConfigError(f"templates[{t['id']}]의 relations에 정의되지 않은 상대가 있습니다")
    group = config.get("group", {})
    _check_per_group(group.get("corruptions_per_group"), "group")
    for split, override in (group.get("by_split") or {}).items():
        where = f"group.by_split.{split}"
        if split not in SPLIT_NAMES:
            raise ConfigError(f"{where}: 모르는 묶음 이름입니다 (쓸 수 있는 것: {', '.join(SPLIT_NAMES)})")
        unknown = set(override) - set(GROUP_OVERRIDE_KEYS)
        if unknown:
            raise ConfigError(f"{where}: 바꿀 수 없는 값입니다: {sorted(unknown)}")
        if "corruptions_per_group" in override:
            _check_per_group(override["corruptions_per_group"], where)
        for key in GROUP_OVERRIDE_KEYS[1:]:
            if key in override and not 0 <= float(override[key]) <= 1:
                raise ConfigError(f"{where}.{key}는 0~1 사이여야 합니다")


def _check_per_group(per_group: Any, where: str) -> None:
    # 0은 받지 않는다. 프롬프트(datagen-v1)가 [망가뜨릴 것]이 비는 경우를 다루지 않는다
    if not per_group or min(per_group) < 1 or max(per_group) > 6:
        raise ConfigError(f"{where}.corruptions_per_group는 1~6 사이 정수 목록이어야 합니다")


def group_settings(config: dict[str, Any], split: str) -> dict[str, Any]:
    """그 묶음의 구성 값: group의 값에 group.by_split.<묶음>을 덮어쓴 것."""
    group = config["group"]
    base = {key: group[key] for key in GROUP_OVERRIDE_KEYS}
    return {**base, **(group.get("by_split") or {}).get(split, {})}


def parse_ratios(text: str | None, config: dict[str, Any]) -> dict[str, float]:
    """`train=0.8,validation=0.1,test=0.1` 또는 `0.8,0.1,0.1`. 없으면 설정값. 합이 1이 되게 맞춘다."""
    if text is None:
        raw = {k: float(v) for k, v in config["splits"].items()}
    else:
        parts = [p.strip() for p in text.split(",") if p.strip()]
        if all("=" in p for p in parts):
            raw = {p.split("=", 1)[0].strip(): float(p.split("=", 1)[1]) for p in parts}
        elif len(parts) == len(SPLIT_NAMES) and not any("=" in p for p in parts):
            raw = dict(zip(SPLIT_NAMES, (float(p) for p in parts), strict=True))
        else:
            raise ConfigError(f"--split-ratios를 읽을 수 없습니다: {text!r}")
    unknown = set(raw) - set(SPLIT_NAMES)
    if unknown:
        raise ConfigError(f"모르는 묶음 이름: {sorted(unknown)} (쓸 수 있는 것: {', '.join(SPLIT_NAMES)})")
    if any(v < 0 for v in raw.values()) or sum(raw.values()) <= 0:
        raise ConfigError("묶음 비율은 0 이상이고 합이 0보다 커야 합니다")
    total = sum(raw.values())
    return {name: raw[name] / total for name in SPLIT_NAMES if raw.get(name, 0) > 0}


# ---------------------------------------------------------------- 나누기
def _largest_remainder(total: int, ratios: dict[str, float], *, minimum: int) -> dict[str, int]:
    """`total`개를 비율대로 나눈다. 묶음마다 적어도 `minimum`개."""
    names = list(ratios)
    if total < minimum * len(names):
        raise ConfigError(f"상황 틀이 {total}개뿐이라 묶음 {len(names)}개에 겹치지 않게 나눌 수 없습니다")
    counts = dict.fromkeys(names, minimum)
    rest = total - minimum * len(names)
    exact = {n: ratios[n] * rest for n in names}
    for n in names:
        counts[n] += math.floor(exact[n])
    left = total - sum(counts.values())
    by_remainder = sorted(names, key=lambda n: (-(exact[n] - math.floor(exact[n])), names.index(n)))
    for n in by_remainder[:left]:
        counts[n] += 1
    return counts


def partition_templates(config: dict[str, Any], ratios: dict[str, float], seed: int) -> dict[str, list[dict]]:
    """상황 틀을 묶음끼리 겹치지 않게 나눈다. 시드와 비율에만 달려 있고 묶음 수와는 무관하다."""
    templates = sorted(config["templates"], key=lambda t: t["id"])
    random.Random(f"{seed}:templates").shuffle(templates)
    counts = _largest_remainder(len(templates), ratios, minimum=1)
    pools: dict[str, list[dict]] = {}
    start = 0
    for name in ratios:
        pools[name] = templates[start : start + counts[name]]
        start += counts[name]
    return pools


def _hits(count_before: int, rate: float) -> bool:
    """비율 `rate`를 난수 없이 고르게 채운다. `count_before`번째(0부터) 차례가 해당하는가."""
    return math.floor((count_before + 1) * rate) > math.floor(count_before * rate)


class _SplitState:
    def __init__(self) -> None:
        self.groups = 0
        self.subtypes: Counter[str] = Counter()
        self.ack = 0  # promise_to_ack 건수
        self.eligible = 0  # minimal_edit가 될 수 있는 건수


# ---------------------------------------------------------------- 계획
def build_plan(
    config: dict[str, Any],
    *,
    groups: int,
    seed: int,
    ratios: dict[str, float],
    id_prefix: str,
) -> Plan:
    if groups < 0:
        raise ConfigError("--groups는 0 이상이어야 합니다")
    pools = partition_templates(config, ratios, seed)
    template_split = {t["id"]: name for name, pool in pools.items() for t in pool}
    settings = {name: group_settings(config, name) for name in ratios}
    registers: list[str] = list(config["registers"])
    states = {name: _SplitState() for name in ratios}
    specs: list[GroupSpec] = []

    for index in range(groups):
        # 묶음: 지금까지 가장 모자란 쪽. 앞쪽 결과가 뒤에 달려 있지 않아 --groups를 늘려도 그대로다.
        split = max(
            ratios, key=lambda n: (ratios[n] * (index + 1) - states[n].groups, -list(ratios).index(n))
        )
        state = states[split]
        group_cfg = settings[split]
        per_group: list[int] = list(group_cfg["corruptions_per_group"])
        rng = random.Random(f"{seed}:group:{index}")

        template = pools[split][state.groups % len(pools[split])]
        relation = rng.choice(template["relations"])
        register_to = rng.choice(config["relations"][relation]["registers_to"])
        register_from = rng.choice([r for r in registers if r != register_to])
        intent = rng.choice(template["intents"])
        variation = config.get("variation", {})
        scenario = Scenario(
            template_id=template["id"],
            situation=template["situation"],
            relation=relation,
            address=config["relations"][relation].get("address", ""),
            intent=intent,
            register_from=register_from,
            register_to=register_to,
            length_hint=rng.choice(variation.get("length") or [""]),
            style_hint=rng.choice(variation.get("style") or [""]),
        )

        want = per_group[state.groups % len(per_group)]
        order = sorted((s.key for s in SUBTYPES), key=lambda k: (state.subtypes[k], rng.random()))
        chosen: list[str] = []
        for key in order:
            if len(chosen) == want:
                break
            if not any(conflicts(key, other) for other in chosen):
                chosen.append(key)

        promise_deadline: bool | None = None
        features: set[str] = set()
        corruptions: list[CorruptionSpec] = []
        for slot, key in enumerate(chosen, start=1):
            st = SUBTYPE_BY_KEY[key]
            state.subtypes[key] += 1
            features.update(st.requires)
            target = rng.choice(VALUE_FEATURES) if st.any_value else None
            if target:
                features.add(target)
            extra: tuple[str, ...] = ()
            if key == "promise_to_ack":
                promise_deadline = _hits(state.ack, float(group_cfg["promise_deadline_rate"]))
                state.ack += 1
                if promise_deadline:
                    extra = ("fact_changed",)
            minimal = False
            if st.minimal_edit_ok:
                minimal = _hits(state.eligible, float(group_cfg["minimal_edit_rate"]))
                state.eligible += 1
            corruptions.append(CorruptionSpec(slot, key, labels_for(key, extra=extra), minimal, target))

        specs.append(
            GroupSpec(
                index=index,
                group_id=f"{id_prefix}-{index:06d}",
                split=split,
                scenario=scenario,
                features=tuple(f for f in FEATURES if f in features),
                promise_deadline=promise_deadline,
                restyled_normal=_hits(state.groups, float(group_cfg["restyled_normal_rate"])),
                corruptions=tuple(corruptions),
            )
        )
        state.groups += 1

    return Plan(groups=tuple(specs), template_split=template_split, ratios=dict(ratios), seed=seed)


# ---------------------------------------------------------------- 요약 (dry-run이 찍는다)
def select_groups(plan: Plan, only_splits: frozenset[str] | None) -> tuple[GroupSpec, ...]:
    """이번 실행이 만들 묶음. `only_splits`가 있으면 그 묶음의 것만 (계획 자체는 그대로다)."""
    if only_splits is None:
        return plan.groups
    return tuple(g for g in plan.groups if g.split in only_splits)


def parse_only_splits(text: str | None, ratios: dict[str, float]) -> frozenset[str] | None:
    if text is None:
        return None
    names = frozenset(p.strip() for p in text.split(",") if p.strip())
    if not names or names - set(ratios):
        raise ConfigError(f"--only-splits를 읽을 수 없습니다: {text!r} (쓸 수 있는 것: {', '.join(ratios)})")
    return names


def summarize(
    plan: Plan, *, done: set[str] | None = None, only_splits: frozenset[str] | None = None
) -> dict[str, Any]:
    done = done or set()
    per_split: dict[str, dict[str, int]] = {}
    for name in plan.ratios:
        used = {g.scenario.template_id for g in plan.groups if g.split == name}
        per_split[name] = {
            "groups": 0,
            "pairs": 0,
            "normal": 0,
            "violation": 0,
            "templates_assigned": sum(1 for s in plan.template_split.values() if s == name),
            "templates_used": len(used),
        }
    subtypes: Counter[str] = Counter()
    labels: Counter[str] = Counter()
    relations: Counter[str] = Counter()
    restyled = minimal = multi = 0
    for g in plan.groups:
        row = per_split[g.split]
        row["groups"] += 1
        row["pairs"] += g.pair_count
        row["normal"] += 1 + int(g.restyled_normal)
        row["violation"] += len(g.corruptions)
        relations[g.scenario.relation] += 1
        restyled += int(g.restyled_normal)
        for c in g.corruptions:
            subtypes[c.subtype] += 1
            minimal += int(c.minimal_edit)
            on = [name for name in LABELS if c.labels[name]]
            multi += int(len(on) > 1)
            labels.update(on)
    total_groups = len(plan.groups)
    selected = select_groups(plan, only_splits)
    return {
        "groups": total_groups,
        "groups_done": sum(1 for g in plan.groups if g.group_id in done),
        "groups_selected": len(selected),
        "calls": sum(1 for g in selected if g.group_id not in done),
        "pairs": sum(g.pair_count for g in plan.groups),
        "normal_pairs": total_groups + restyled,
        "normal_faithful": total_groups,
        "normal_restyled": restyled,
        "violation_pairs": sum(len(g.corruptions) for g in plan.groups),
        "violation_minimal_edit": minimal,
        "violation_multi_label": multi,
        "subtypes": {s.key: subtypes[s.key] for s in SUBTYPES},
        "labels": {name: labels[name] for name in LABELS},
        "relations": dict(sorted(relations.items(), key=lambda kv: (-kv[1], kv[0]))),
        "splits": per_split,
    }
