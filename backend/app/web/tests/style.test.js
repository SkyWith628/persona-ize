import assert from "node:assert/strict";
import { test } from "node:test";

import { levelOfFormality, stylePanel, styleView } from "../js/lib/style.js";

// GET /v1/contacts/{id}/graph의 style (backend/tests/test_contact_graph_style.py의 c3와 같은 모양)
const STYLE = {
  target: { version: 1, formality: 3, friendliness: 4, directness: 4, length: "same", emoji: "none", address_term: null },
  speech: [
    { value: "hae", start: "2026-10-06", end: "2026-10-21", count: 4, status: "previous", message_ids: ["c3:m00", "c3:m02", "c3:m04", "c3:m06"], trigger: null },
    {
      value: "hapsyo",
      start: "2026-10-21",
      end: null,
      count: 3,
      status: "confirmed",
      message_ids: ["c3:m08", "c3:m10", "c3:m12"],
      trigger: { event: "파트장 발령", at: "2026-10-17" },
    },
  ],
  address: [
    { value: "서연아", start: "2026-10-07", end: "2026-10-21", count: 1, status: "previous", message_ids: ["c3:m02"], trigger: null },
    { value: "서연 파트장님", start: "2026-10-21", end: null, count: 1, status: "candidate", message_ids: ["c3:m08"], trigger: null },
  ],
  voice: { based_on: 7, traits: ["길이: 메시지 하나가 보통 20자 안팎, 문장 1개", "마침표: 문장 끝에 찍음 (7건 중 5건)"] },
  gaps: [{ kind: "address_missing", observed: "서연 파트장님", target: "", count: 1 }],
  based_on_messages: 7,
  built_at: "2026-11-18T02:18:54.629731Z",
};

const copy = (patch = {}) => ({ ...structuredClone(STYLE), ...patch });

test("목표: 축은 단계와 말로, 격식에는 뜻하는 말투 단계를 함께 적는다", () => {
  const { target } = styleView(STYLE);
  assert.equal(target.present, true);
  assert.equal(target.version, 1);
  assert.deepEqual(
    target.rows.map((r) => `${r.label}: ${r.text}`),
    ["격식: 3단계 · 보통 존댓말 (해요체)", "친근함: 4단계 · 친근하게", "직접성: 4단계 · 분명하게", "길이: 초안만큼", "이모지: 안 써요", "호칭: 없음"],
  );
  assert.deepEqual([1, 2, 3, 4, 5, 0, "x"].map(levelOfFormality), ["hae", "hae", "haeyo", "hapsyo", "hapsyo", "", ""]);
});

test("관찰: 말투 구간은 시간 순으로, 바뀐 구간에 계기 사건이 붙는다", () => {
  const { observed } = styleView(STYLE);
  assert.equal(observed.present, true);
  assert.equal(observed.basedOnText, "내 메시지 7건 기준");
  const [before, now] = observed.speech;
  assert.deepEqual(
    [before.label, before.period, before.countText, before.statusLabel, before.current, before.trigger],
    ["반말", "2026-10-06 ~ 2026-10-21", "4건", "이전", false, ""],
  );
  assert.deepEqual(
    [now.label, now.period, now.countText, now.statusLabel, now.current, now.trigger],
    ["합쇼체", "2026-10-21부터", "3건", "지금", true, "파트장 발령 (2026-10-17)"],
  );
  assert.equal(now.evidence, "c3:m08, c3:m10, c3:m12");
  assert.deepEqual(
    observed.address.map((a) => [a.label, a.period, a.countText, a.statusLabel]),
    [
      ["'서연아'", "2026-10-07 ~ 2026-10-21", "1회", "이전"],
      ["'서연 파트장님'", "2026-10-21부터", "1회", "1회 관찰"],
    ],
  );
  assert.equal(observed.voice.length, 2);
});

test("차이: 호칭이 설정에 없으면 목표의 호칭 줄과 지금 호칭 구간에 표시한다", () => {
  const view = styleView(STYLE);
  assert.equal(view.state, "gap");
  assert.equal(view.headline, "쓰려는 말투와 써 온 말투가 1곳 달라요.");
  assert.deepEqual(view.gaps, [{ kind: "address_missing", text: "설정에는 호칭이 없는데 메시지에서는 호칭을 썼어요: '서연 파트장님' (1회)" }]);
  assert.deepEqual(view.target.rows.filter((r) => r.gap).map((r) => r.key), ["address_term"]);
  assert.deepEqual(view.observed.address.map((a) => a.gap), [false, true]);
  assert.ok(view.observed.speech.every((s) => !s.gap));
});

test("차이: 반말/존댓말이 갈리면 격식 줄과 지금 말투 구간에 표시한다", () => {
  const view = styleView(
    copy({
      target: { ...STYLE.target, version: 2, formality: 1, address_term: "파트장님" },
      gaps: [
        { kind: "address_differs", observed: "서연님", target: "파트장님", count: 2 },
        { kind: "speech_side", observed: "hapsyo", target: "hae", count: 3 },
      ],
    }),
  );
  assert.deepEqual(
    view.gaps.map((g) => g.text),
    ["설정의 호칭은 '파트장님'인데 메시지에서는 다른 호칭을 썼어요: '서연님' (2회)", "설정의 격식은 1단계(반말)인데 지금은 합쇼체로 쓰고 있어요 (3건)."],
  );
  assert.equal(view.headline, "쓰려는 말투와 써 온 말투가 2곳 달라요.");
  assert.deepEqual(view.target.rows.filter((r) => r.gap).map((r) => r.key), ["formality", "address_term"]);
  assert.deepEqual(view.observed.speech.map((s) => s.gap), [false, true]);
  assert.equal(view.target.rows.at(-1).text, "'파트장님'");
});

test("목표가 없으면 '설정 없음', 관찰이 없으면 그 사실을 보여 준다", () => {
  const observedOnly = styleView(copy({ target: null, gaps: [] }));
  assert.equal(observedOnly.state, "observed_only");
  assert.equal(observedOnly.target.present, false);
  assert.match(observedOnly.target.emptyText, /^설정 없음/);
  assert.equal(observedOnly.observed.speech.length, 2);

  const targetOnly = styleView(copy({ speech: [], address: [], voice: null, gaps: [], based_on_messages: 0 }));
  assert.equal(targetOnly.state, "target_only");
  assert.equal(targetOnly.observed.present, false);
  assert.match(targetOnly.observed.emptyText, /^관찰 없음 — 이 상대에게 보낸 내 메시지가 아직 없어요/);

  // 메시지는 봤지만 말투를 읽지 못한 경우는 다르게 말한다
  const unread = styleView(copy({ speech: [], address: [], voice: null, gaps: [], based_on_messages: 2 }));
  assert.match(unread.observed.emptyText, /내 메시지 2건에서는 말투를 읽지 못했어요/);
});

test("어긋나지 않으면 'match', 관찰이 없으면 서버가 준 차이도 보이지 않는다", () => {
  const match = styleView(copy({ gaps: [] }));
  assert.equal(match.state, "match");
  assert.ok(match.target.rows.every((r) => !r.gap));

  const noObservation = styleView(copy({ speech: [], address: [], voice: null }));
  assert.equal(noObservation.state, "target_only");
  assert.deepEqual(noObservation.gaps, []);
});

test("모르는 값은 버린다: 단계 밖 말투, 범위 밖 축, 모르는 차이 종류, 날짜가 아닌 글자", () => {
  const view = styleView(
    copy({
      target: { version: "x", formality: 9, friendliness: 2, directness: null, length: "huge", emoji: "rare", address_term: "  " },
      speech: [{ value: "<b>", start: "2026-10-01", count: 1, status: "confirmed" }, { value: "haeyo", start: "어제", end: "<i>", count: -3, status: "???", message_ids: "c1" }],
      address: [{ value: "", count: 2 }],
      gaps: [{ kind: "made_up", observed: "x", target: "y", count: 1 }, { kind: "speech_side", observed: "nope", target: "hae" }, null],
    }),
  );
  assert.deepEqual(view.target.rows.map((r) => r.key), ["friendliness", "emoji", "address_term"]);
  assert.equal(view.target.version, null);
  assert.equal(view.observed.speech.length, 1);
  const [only] = view.observed.speech;
  assert.deepEqual([only.label, only.period, only.countText, only.statusLabel, only.evidence], ["해요체", "", "", "이전", ""]);
  assert.deepEqual(view.observed.address, []);
  assert.deepEqual(view.gaps, []);
  assert.equal(view.state, "match");
});

test("stylePanel: style이 없을 때 무엇을 보일지", () => {
  assert.equal(stylePanel({ enabled: true, style: STYLE }).kind, "ok");
  const off = stylePanel({ enabled: false, nodes: [], edges: [] });
  assert.equal(off.kind, "off");
  assert.match(off.text, /맥락 그래프를 쓰지 않아서/);
  const none = stylePanel({ enabled: true, center_id: null, nodes: [], edges: [] });
  assert.equal(none.kind, "none");
  assert.match(none.text, /아직 견줄 것이 없어요/);
  // 목표도 관찰도 못 읽는 style은 없는 것과 같다
  assert.equal(stylePanel({ enabled: true, style: { target: null, speech: [], address: [], voice: null, gaps: [] } }).kind, "none");
  for (const bad of [null, undefined, "x", { style: "x" }]) assert.equal(stylePanel(bad).kind, "none");
});

test("격식 1단계는 단계 이름이 곧 말투 단계라 괄호를 덧붙이지 않는다", () => {
  const rows = (formality) => styleView(copy({ target: { ...STYLE.target, formality } })).target.rows[0].text;
  assert.equal(rows(1), "1단계 · 반말");
  assert.equal(rows(2), "2단계 · 편한 존댓말 (반말)");
  assert.equal(rows(5), "5단계 · 아주 격식 있게 (합쇼체)");
});
