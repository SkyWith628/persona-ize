import assert from "node:assert/strict";
import { test } from "node:test";

import { EVENT_KINDS, GraphSummary, eventKind, kindLabel } from "../mobile.js";

const node = (id, kind, extra = {}) => ({ id, name: id, kind, summary: null, is_contact: false, ...extra });
const edge = (id, source, target, validAt, current = true) => ({ id, source, target, fact: `사실 ${id}`, valid_at: validAt, current });

const graph = {
  enabled: true,
  center_id: "c",
  nodes: [
    node("c", "person", { is_contact: true }),
    node("p1", "person"),
    node("e1", "event", { event_type: "promise", importance: 9, summary: "주말 약속" }),
    node("e2", "event", { event_type: "conflict", importance: 3 }),
    node("e3", "event", { event_type: "weird" }),
  ],
  edges: [
    edge("a", "c", "e1", "2026-11-30T16:00:00Z"), // 한국 시간 12/1
    edge("b", "p1", "e1", "2026-11-02T00:00:00Z"),
    edge("d", "c", "e2", "2026-10-05T00:00:00Z", false),
    edge("f", "c", "p1", null),
  ],
};

test("모르는 사건 종류는 기타로 본다", () => {
  assert.equal(eventKind("promise"), "promise");
  assert.equal(eventKind("weird"), "other");
  assert.equal(eventKind(undefined), "other");
  assert.equal(kindLabel("conflict"), "갈등");
  assert.equal(EVENT_KINDS.length, 8);
});

test("사건마다 사실·사람·시점·지난 일 여부를 묶는다", () => {
  const { events, highlights, looseFacts } = GraphSummary.build(graph);
  assert.deepEqual(events.map((event) => event.id), ["e1", "e2", "e3"]);
  const [e1, e2, e3] = events;
  assert.deepEqual(e1.people.map((person) => person.id), ["p1"]); // 상대 본인은 빼고
  assert.equal(e1.headline, "주말 약속");
  assert.equal(e1.current, true);
  assert.equal(e2.current, false);
  assert.equal(e2.headline, "사실 d");
  assert.equal(e3.kind, "other");
  assert.equal(e3.importance, 5);
  assert.equal(e3.date, null);
  assert.deepEqual(looseFacts.map((fact) => fact.id), ["f"]);
  assert.deepEqual(highlights.map((event) => event.id), ["e1", "e2", "e3"]);
});

test("고리에는 중요한 것만 올리고 최근 순으로 놓는다", () => {
  const { highlights } = GraphSummary.build(graph, 2);
  assert.deepEqual(highlights.map((event) => event.id), ["e1", "e3"]);
});

test("달별 묶음과 짧은 날짜는 한국 시간이다", () => {
  const { events } = GraphSummary.build(graph);
  assert.deepEqual(GraphSummary.months(events).map((month) => [month.title, month.events.length]),
    [["2026년 12월", 1], ["2026년 10월", 1], ["날짜 모름", 1]]);
  assert.equal(GraphSummary.short(events[0].date), "12/1");
});

test("고리 자리는 12시 방향부터", () => {
  assert.deepEqual(GraphSummary.ringPoint(0, 4), { x: 0.5, y: 0.5 - 0.34 });
  assert.deepEqual(GraphSummary.ringPoint(0, 0), { x: 0.5, y: 0.5 });
});
