// 상대 상세의 "목표 대 관찰": 이 상대에게 쓰려는 말투(저장된 설정)와 실제로 써 온 말투(대화에서 읽은 구간·호칭·말버릇)를
// 나란히 보여 준다. 차이가 있으면 위에 따로 적고 어긋난 줄에 표시한다. 읽기만 한다 — 설정은 위의 말투 설정에서 고친다.
// 데이터: GET /v1/contacts/{id}/graph의 style. 무엇을 어떤 말로 보일지는 lib/style.js가 정한다.

import { api } from "../api.js";
import { stylePanel } from "../lib/style.js";
import { h, uid } from "../ui/dom.js";
import { loadInto, note, tag } from "../ui/parts.js";

const GAP_MARK = () => h("span", { class: "style-gap-mark" }, h("span", { "aria-hidden": "true" }, "≠ "), "다름");

function targetColumn(target) {
  const titleId = uid("style-target");
  return h(
    "section",
    { class: "style-col", "aria-labelledby": titleId },
    h("h3", { class: "style-col-title", id: titleId }, "쓰려는 말투 ", h("span", { class: "muted" }, "목표"), target.version ? [" ", tag(`설정 v${target.version}`)] : null),
    target.present
      ? h(
          "dl",
          { class: "style-rows" },
          target.rows.map((row) => [
            h("dt", { class: row.gap ? "is-gap" : null }, row.label),
            h("dd", { class: row.gap ? "is-gap" : null }, row.text, row.gap ? [" ", GAP_MARK()] : null),
          ]),
        )
      : h("p", { class: "style-empty" }, target.emptyText),
  );
}

/** 구간 한 줄: 값 · 기간 · 건수 · 상태, 그 아래 계기 사건과 근거 메시지. */
function segmentItem(seg) {
  return h(
    "li",
    { class: ["style-seg", seg.current ? "is-current" : "", seg.gap ? "is-gap" : ""] },
    h(
      "p",
      { class: "style-seg-main" },
      h("span", { class: "style-seg-value" }, seg.label),
      " ",
      tag(seg.statusLabel, seg.status === "confirmed" ? "accent" : ""),
      seg.gap ? [" ", GAP_MARK()] : null,
    ),
    h("p", { class: "style-seg-meta" }, [seg.period, seg.countText].filter(Boolean).join(" · ")),
    seg.trigger ? h("p", { class: "style-seg-trigger" }, h("span", { class: "style-seg-trigger-label" }, "바뀐 계기"), " ", seg.trigger) : null,
    seg.evidence ? h("p", { class: "style-seg-evidence" }, h("span", { class: "sr-only" }, "근거 메시지: "), seg.evidence) : null,
  );
}

function observedGroup(label, items) {
  if (!items.length) return null;
  return [h("h4", { class: "style-group-title" }, label), h("ol", { class: "style-segs" }, items.map(segmentItem))];
}

function observedColumn(observed) {
  const titleId = uid("style-observed");
  return h(
    "section",
    { class: "style-col", "aria-labelledby": titleId },
    h(
      "h3",
      { class: "style-col-title", id: titleId },
      "써 온 말투 ",
      h("span", { class: "muted" }, "관찰"),
      observed.basedOnText ? [" ", tag(observed.basedOnText)] : null,
    ),
    observed.present
      ? [
          observedGroup("말투 흐름", observed.speech),
          observedGroup("호칭", observed.address),
          observed.voice.length
            ? [h("h4", { class: "style-group-title" }, "말버릇"), h("ul", { class: "style-voice" }, observed.voice.map((line) => h("li", null, line)))]
            : null,
        ]
      : h("p", { class: "style-empty" }, observed.emptyText),
  );
}

function render(graph) {
  const panel = stylePanel(graph);
  if (panel.kind !== "ok") return h("p", { class: "style-empty" }, panel.text);
  const view = panel.view;
  const summary =
    view.state === "gap"
      ? h(
          "div",
          { class: "note note-warn style-summary" },
          h("p", { class: "style-summary-title" }, view.headline),
          h("ul", { class: "style-gaps" }, view.gaps.map((gap) => h("li", null, gap.text))),
        )
      : note(view.headline, view.state === "match" ? "ok" : "");
  return [summary, h("div", { class: "style-compare" }, targetColumn(view.target), observedColumn(view.observed))];
}

/**
 * @param {HTMLElement} box 이 구역이 들어갈 section
 * @param {{contact: {id: string}}} opts
 * @returns {() => void} 다시 읽기 (말투 설정을 저장한 뒤 부른다)
 */
export function mountStylePanel(box, { contact }) {
  const body = h("div", { class: "style-panel" });
  box.replaceChildren(
    h("h2", { class: "section-title" }, "목표 대 관찰"),
    h("p", { class: "section-lead" }, "이 상대에게 쓰려는 말투(저장한 설정)와 가져온 대화에서 실제로 써 온 말투를 나란히 봐요. 여기서는 아무것도 바뀌지 않아요."),
    body,
  );
  return loadInto(body, { lines: 4, load: () => api.contacts.graph(contact.id), render });
}
