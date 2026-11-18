// "목표 대 관찰" 화면의 순수 로직. 테스트: tests/style.test.js
// 서버 응답(GET /v1/contacts/{id}/graph의 style) → 화면에 보일 줄과 상태. PC 웹과 모바일 웹이 같이 쓴다.
//  목표: 이 상대에게 쓰려는 말투(저장된 설정의 축·호칭) / 관찰: 실제로 써 온 말투(구간·호칭·말버릇) / 차이
// 격식 숫자를 말로 바꾸는 표와 말투 단계 이름은 lib/persona.js의 것을 그대로 쓴다(설정 화면과 같은 말).

import { EMOJI_OPTIONS, LENGTH_OPTIONS, LIMITS, SCALES, dayText, evidenceText, levelLabel, optionLabel, stepLabel } from "./persona.js";

function count(value) {
  const n = Math.round(Number(value));
  return Number.isFinite(n) && n > 0 ? n : 0;
}

function text(value, max = 200) {
  return String(value ?? "").trim().slice(0, max);
}

function step(value) {
  const n = Number(value);
  return Number.isInteger(n) && n >= 1 && n <= 5 ? n : null;
}

/** 설정의 격식이 뜻하는 말투 단계 (backend/app/ai/register.py의 level_of_formality와 같다). */
export function levelOfFormality(formality) {
  const n = step(formality);
  if (n === null) return "";
  if (n <= 2) return "hae";
  return n === 3 ? "haeyo" : "hapsyo";
}

/** 목표(저장된 설정) → 줄. 값이 범위를 벗어난 축은 뺀다. 줄이 하나도 없으면 목표가 없는 것으로 본다. */
function targetRows(target) {
  const rows = [];
  for (const scale of SCALES) {
    const n = step(target[scale.field]);
    if (n === null) continue;
    const word = stepLabel(scale.field, n);
    let line = `${n}단계 · ${word}`;
    // 격식은 관찰(합쇼체·해요체·반말)과 바로 견줄 수 있게 뜻하는 말투 단계를 함께 적는다 (1단계 '반말'처럼 같은 말이면 생략)
    const level = scale.field === "formality" ? levelLabel(levelOfFormality(n)) : "";
    if (level && level !== word) line += ` (${level})`;
    rows.push({ key: scale.field, label: scale.label, text: line, gap: false });
  }
  const length = optionLabel(LENGTH_OPTIONS, target.length);
  if (length) rows.push({ key: "length", label: "길이", text: length, gap: false });
  const emoji = optionLabel(EMOJI_OPTIONS, target.emoji);
  if (emoji) rows.push({ key: "emoji", label: "이모지", text: emoji, gap: false });
  if (rows.length) {
    const term = text(target.address_term, LIMITS.address_term);
    rows.push({ key: "address_term", label: "호칭", text: term ? `'${term}'` : "없음", gap: false });
  }
  return rows;
}

function period(segment) {
  const start = dayText(segment?.start);
  const end = dayText(segment?.end);
  if (!start) return "";
  return end ? `${start} ~ ${end}` : `${start}부터`;
}

const STATUSES = ["confirmed", "candidate", "previous"];

/** 관찰 구간 하나 → 화면용. kind: "speech"(말투) | "address"(호칭). 쓸 수 없는 값이면 null. */
function segmentView(segment, kind) {
  const label = kind === "speech" ? levelLabel(segment?.value) : text(segment?.value, LIMITS.address_term);
  if (!label) return null;
  const n = count(segment?.count);
  const status = STATUSES.includes(segment?.status) ? segment.status : "previous";
  let statusLabel = "이전";
  if (status === "confirmed") statusLabel = "지금";
  // 후보: 말투는 최근 메시지에 다시 안 보인 마지막 구간, 호칭은 한 번만 본 것 — 얼마나 얇은 근거인지 그대로 적는다
  else if (status === "candidate") statusLabel = kind === "speech" ? "최근엔 안 보임" : n === 1 ? "1회 관찰" : "후보";
  const event = text(segment?.trigger?.event);
  const at = dayText(segment?.trigger?.at);
  return {
    key: `${kind}:${String(segment?.value ?? "")}:${dayText(segment?.start)}`,
    value: String(segment?.value ?? ""),
    label: kind === "address" ? `'${label}'` : label,
    period: period(segment),
    countText: n ? `${n}${kind === "speech" ? "건" : "회"}` : "",
    status,
    statusLabel,
    current: status !== "previous",
    gap: false,
    evidence: evidenceText(segment?.message_ids),
    trigger: event ? `${event}${at ? ` (${at})` : ""}` : "", // 말투가 바뀐 구간에 붙는 계기 사건
  };
}

function segments(list, kind) {
  return (Array.isArray(list) ? list : []).map((segment) => segmentView(segment, kind)).filter(Boolean);
}

/** 차이 한 건 → 문장. 모르는 종류·빈 값이면 null. */
function gapView(gap, target) {
  const kind = String(gap?.kind ?? "");
  const n = count(gap?.count);
  if (kind === "address_missing" || kind === "address_differs") {
    const observed = text(gap?.observed, LIMITS.address_term);
    if (!observed) return null;
    const times = n ? ` (${n}회)` : "";
    const saved = text(gap?.target, LIMITS.address_term);
    if (kind === "address_differs" && saved) {
      return { kind, field: "address_term", observed, text: `설정의 호칭은 '${saved}'인데 메시지에서는 다른 호칭을 썼어요: '${observed}'${times}` };
    }
    return { kind: "address_missing", field: "address_term", observed, text: `설정에는 호칭이 없는데 메시지에서는 호칭을 썼어요: '${observed}'${times}` };
  }
  if (kind === "speech_side") {
    const observed = levelLabel(gap?.observed);
    const wanted = levelLabel(gap?.target);
    if (!observed || !wanted) return null;
    const n5 = step(target?.formality);
    const setting = n5 === null ? wanted : `${n5}단계(${wanted})`; // 조사를 고르지 않아도 되는 꼴로 적는다
    return {
      kind,
      field: "formality",
      observed: String(gap.observed),
      text: `설정의 격식은 ${setting}인데 지금은 ${observed}로 쓰고 있어요${n ? ` (${n}건)` : ""}.`,
    };
  }
  return null;
}

/**
 * 응답의 style → 화면 표시용. style이 없으면 null (그때 무엇을 보일지는 stylePanel이 정한다).
 *
 * state: "gap"(목표와 관찰이 어긋남) · "match"(둘 다 있고 어긋나지 않음) · "target_only"(관찰 없음) ·
 *        "observed_only"(설정 없음) · "empty"(둘 다 없음 — 서버는 이때 style을 주지 않는다)
 * - target: { present, version, rows: [{ key, label, text, gap }], emptyText }
 * - observed: { present, speech, address, voice: [줄], basedOnText, emptyText }
 *   speech·address의 항목: { label, period, countText, statusLabel, current, gap, evidence, trigger }
 * - gaps: [{ kind, text }] — 호칭 → 말투 순(서버 순서 그대로)
 * gap=true인 줄·구간은 차이가 난 자리다(화면이 눈에 띄게 표시한다).
 */
export function styleView(style) {
  if (!style || typeof style !== "object") return null;

  const rawTarget = style.target && typeof style.target === "object" ? style.target : null;
  const rows = rawTarget ? targetRows(rawTarget) : [];
  const version = count(rawTarget?.version);
  const target = {
    present: rows.length > 0,
    version: rows.length ? version || null : null,
    rows,
    emptyText: "설정 없음 — 이 상대에게 저장한 말투 설정이 아직 없어요.",
  };

  const speech = segments(style.speech, "speech");
  const address = segments(style.address, "address");
  const voice = (Array.isArray(style.voice?.traits) ? style.voice.traits : []).map((line) => text(line)).filter(Boolean);
  const basedOn = count(style.based_on_messages);
  const present = speech.length > 0 || address.length > 0 || voice.length > 0;
  const observed = {
    present,
    speech,
    address,
    voice,
    basedOnText: basedOn ? `내 메시지 ${basedOn}건 기준` : "",
    emptyText: basedOn
      ? `관찰 없음 — 내 메시지 ${basedOn}건에서는 말투를 읽지 못했어요.`
      : "관찰 없음 — 이 상대에게 보낸 내 메시지가 아직 없어요. 대화를 가져오면 여기에 나와요.",
  };

  // 차이는 목표와 관찰이 둘 다 있을 때만 뜻이 있다 (서버도 그때만 계산한다)
  const gaps = target.present && present ? (Array.isArray(style.gaps) ? style.gaps : []).map((gap) => gapView(gap, rawTarget)).filter(Boolean) : [];
  for (const gap of gaps) {
    const row = rows.find((r) => r.key === gap.field);
    if (row) row.gap = true;
    const list = gap.field === "formality" ? speech : address;
    // 어긋난 관찰은 지금 쓰는 구간이다 — 같은 값의 옛 구간이 아니라 마지막 것에 표시한다
    const hit = list.findLast((seg) => seg.value === gap.observed && seg.current);
    if (hit) hit.gap = true;
  }

  let state = "empty";
  let headline = "아직 견줄 것이 없어요.";
  if (gaps.length) {
    state = "gap";
    headline = `쓰려는 말투와 써 온 말투가 ${gaps.length}곳 달라요.`;
  } else if (target.present && present) {
    state = "match";
    headline = "쓰려는 말투와 써 온 말투가 어긋나지 않아요.";
  } else if (target.present) {
    state = "target_only";
    headline = "쓰려는 말투만 있어요. 써 온 말투는 아직 관찰하지 못했어요.";
  } else if (present) {
    state = "observed_only";
    headline = "써 온 말투만 있어요. 이 상대의 말투 설정은 아직 없어요.";
  }

  return { state, headline, target, observed, gaps: gaps.map(({ kind, text: line }) => ({ kind, text: line })) };
}

/**
 * 그래프 조회 응답 전체 → "목표 대 관찰" 자리에 무엇을 그릴지.
 * kind: "ok"(view를 그린다) · "off"(서버가 맥락 그래프를 쓰지 않는다) · "none"(보여 줄 것이 없다)
 * style 항목이 빠지는 경우는 여럿이다(목표도 관찰도 없음, 서버에서 꺼 둠, 계산 실패) — 응답만으로는 가릴 수
 * 없어 "none" 한 가지로 보이고, 문장도 단정하지 않는다.
 */
export function stylePanel(graph) {
  const view = styleView(graph?.style);
  if (view && view.state !== "empty") return { kind: "ok", view, text: "" };
  if (graph && graph.enabled === false) {
    return { kind: "off", view: null, text: "이 서버는 맥락 그래프를 쓰지 않아서 목표 대 관찰을 보여 주지 않아요. 말투 설정과 첨삭은 그대로 쓸 수 있어요." };
  }
  return { kind: "none", view: null, text: "아직 견줄 것이 없어요. 말투 설정을 저장하거나 대화를 가져오면 여기에 나와요." };
}
