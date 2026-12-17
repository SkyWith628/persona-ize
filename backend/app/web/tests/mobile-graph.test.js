import assert from "node:assert/strict";
import { test } from "node:test";

import { GRAPH_KINDS, GraphSummary } from "../mobile.js";

const node = (id, extra = {}) => ({ id, name: id, kind: "event", summary: "", event_type: null, is_contact: false, ...extra });
const person = (id, extra = {}) => ({ ...node(id), kind: "person", ...extra });
const edge = (id, source, target, extra = {}) => ({ id, source, target, fact: id, valid_at: null, current: true, ...extra });

const graph = {
  enabled: true,
  center_id: "boss",
  nodes: [
    person("boss", { is_contact: true }),
    person("yujeong"),
    person("minsu"),
    node("dinner", { event_type: "schedule", importance: 6 }),
    node("report", { event_type: "request", importance: 9 }),
    node("fight", { event_type: "conflict", importance: 3 }),
    node("odd", { event_type: "something-new" }),
  ],
  edges: [
    edge("e1", "boss", "dinner", { valid_at: "2026-12-17T11:00:00Z" }),
    edge("e2", "yujeong", "dinner", { valid_at: "2026-12-10T11:00:00Z" }),
    edge("e3", "boss", "report", { valid_at: "2026-11-30T15:30:00Z", current: false }),
    edge("e4", "boss", "fight", { valid_at: "2026-10-02T01:00:00Z" }),
    edge("e5", "yujeong", "minsu"),
  ],
};

test("사건은 최근 순, 사람은 상대 본인을 빼고 모은다", () => {
  const { events, looseFacts } = GraphSummary.build(graph);
  assert.deepEqual(events.map((event) => event.id), ["dinner", "report", "fight", "odd"]);
  const dinner = events[0];
  assert.equal(dinner.kind, "schedule");
  assert.deepEqual(dinner.people.map((item) => item.id), ["yujeong"]);
  assert.equal(dinner.time, Date.parse("2026-12-17T11:00:00Z"));
  assert.deepEqual(looseFacts.map((item) => item.id), ["e5"]);
});

test("지난 일: 닿은 사실이 모두 지난 것일 때만, 사실이 없으면 지금 일", () => {
  const byId = Object.fromEntries(GraphSummary.build(graph).events.map((event) => [event.id, event]));
  assert.equal(byId.report.current, false);
  assert.equal(byId.dinner.current, true);
  assert.equal(byId.odd.current, true);
});

test("모르는 종류는 기타, 중요도가 없으면 5", () => {
  const odd = GraphSummary.build(graph).events.find((event) => event.id === "odd");
  assert.equal(odd.kind, "other");
  assert.equal(odd.importance, 5);
  assert.equal(GraphSummary.kindLabel("other"), "기타");
  assert.equal(GRAPH_KINDS.length, 8);
});

test("고리에는 중요도 상위 몇 개를 최근 순으로", () => {
  const { highlights } = GraphSummary.build(graph, 2);
  assert.deepEqual(highlights.map((event) => event.id), ["dinner", "report"]);
  assert.equal(GraphSummary.build(graph).highlights.length, 4);
});

test("달마다 묶고 날짜 없는 일은 날짜 모름 (한국 시간 기준)", () => {
  const { events } = GraphSummary.build(graph);
  const months = GraphSummary.months(events, { offsetMinutes: 540 });
  // 11/30 15:30 UTC는 한국 시간 12/1 00:30 — 12월로 묶인다.
  assert.deepEqual(months.map((month) => [month.title, month.events.map((event) => event.id)]),
    [["2026년 12월", ["dinner", "report"]], ["2026년 10월", ["fight"]], ["날짜 모름", ["odd"]]]);
});

test("고리 자리: 첫 자리는 12시 방향, 비면 가운데", () => {
  assert.deepEqual(GraphSummary.ringPoint(0, 0), { x: 0.5, y: 0.5 });
  const top = GraphSummary.ringPoint(0, 4);
  assert.ok(Math.abs(top.x - 0.5) < 1e-9 && Math.abs(top.y - (0.5 - GraphSummary.radius)) < 1e-9);
  const right = GraphSummary.ringPoint(1, 4);
  assert.ok(Math.abs(right.x - (0.5 + GraphSummary.radius)) < 1e-9);
});
