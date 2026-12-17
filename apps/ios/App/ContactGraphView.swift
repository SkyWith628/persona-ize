import SwiftUI

struct GraphNode: Decodable, Identifiable, Equatable {
    let id: String
    let name: String
    let kind: String
    let summary: String
    let event_type: String?
    let is_contact: Bool
    /// 사건의 중요도 1~10. 사람 노드나 예전 서버에서는 없다.
    var importance: Int?
}

struct GraphEdge: Decodable, Identifiable, Equatable {
    let id: String
    let source: String
    let target: String
    let fact: String
    let valid_at: String?
    let current: Bool
}

struct ContactGraph: Decodable, Equatable {
    let enabled: Bool
    let center_id: String?
    let nodes: [GraphNode]
    let edges: [GraphEdge]
}

// MARK: - 화면에 맞게 다시 묶은 모양 (순수 계산, 테스트 대상)

/// 사건 종류. 서버의 `event_type`(graph/schema.py Event)과 같은 값이고 모르는 값은 기타다.
enum EventKind: String, CaseIterable, Identifiable {
    case request, refusal, apology, schedule, promise, conflict, status, other

    init(_ raw: String?) { self = raw.flatMap(EventKind.init(rawValue:)) ?? .other }

    var id: String { rawValue }

    var label: String {
        switch self {
        case .request: return "부탁"
        case .refusal: return "거절"
        case .apology: return "사과"
        case .schedule: return "일정"
        case .promise: return "약속"
        case .conflict: return "갈등"
        case .status: return "변화"
        case .other: return "기타"
        }
    }

    var systemImage: String {
        switch self {
        case .request: return "hand.raised"
        case .refusal: return "xmark.circle"
        case .apology: return "bubble.left"
        case .schedule: return "calendar"
        case .promise: return "checkmark.seal"
        case .conflict: return "exclamationmark.triangle"
        case .status: return "arrow.triangle.2.circlepath"
        case .other: return "circle.dashed"
        }
    }

    /// 종류마다 한 색. Theme에 있는 의미 색을 먼저 쓰고, 모자란 둘(부탁·사과)만 여기서 정한다.
    var color: Color {
        switch self {
        case .request: return Color(uiColor: Theme.Palette.dynamic(0x7048E8, 0xB197FC))
        case .apology: return Color(uiColor: Theme.Palette.dynamic(0x0C8599, 0x66D9E8))
        case .schedule: return Theme.accent
        case .promise: return Theme.ok
        case .conflict: return Theme.bad
        case .refusal: return Theme.warn
        case .status, .other: return Theme.muted
        }
    }
}

/// 사건 노드 하나와 거기 닿은 사실들.
struct GraphEvent: Identifiable, Equatable {
    let node: GraphNode
    let facts: [GraphEdge]
    /// 사실들의 가장 늦은 시점. 시점이 하나도 없으면 nil.
    let date: Date?
    /// 지금도 유효한 사실이 하나라도 있으면 참.
    let current: Bool
    /// 이 일에 함께 나온 사람 (상대 본인과 다른 사건은 뺀다).
    let people: [GraphNode]

    var id: String { node.id }
    var kind: EventKind { EventKind(node.event_type) }
    var importance: Int { node.importance ?? 5 }
    /// 카드의 한 줄: 노드 요약, 없으면 첫 사실.
    var headline: String? {
        if !node.summary.isEmpty { return node.summary }
        return facts.first?.fact
    }

    static func newestFirst(_ a: GraphEvent, _ b: GraphEvent) -> Bool {
        let left: Date = a.date ?? Date.distantPast
        let right: Date = b.date ?? Date.distantPast
        if left != right { return left > right }
        return a.id < b.id
    }

    /// 중요도가 높은 것 먼저, 같으면 최근 것 먼저.
    static func moreImportant(_ a: GraphEvent, _ b: GraphEvent) -> Bool {
        if a.importance != b.importance { return a.importance > b.importance }
        return newestFirst(a, b)
    }
}

struct MonthGroup: Identifiable, Equatable {
    let title: String
    var events: [GraphEvent]
    var id: String { title }
}

/// 그래프 응답을 화면 모양으로: 위 고리에 올릴 중요한 사건 몇 개 + 아래 타임라인 + 사건에 안 닿은 사실.
struct GraphSummary: Equatable {
    static let ringLimit = 7

    /// 모든 사건, 최근 순.
    let events: [GraphEvent]
    /// 고리에 올릴 사건: 중요도 상위 `ringLimit`개를 최근 순으로.
    let highlights: [GraphEvent]
    /// 사건에 닿지 않은 사실 (사람 사이의 관계 등).
    let looseFacts: [GraphEdge]

    init(_ graph: ContactGraph, ringLimit: Int = GraphSummary.ringLimit) {
        var byId: [String: GraphNode] = [:]
        for node in graph.nodes where byId[node.id] == nil { byId[node.id] = node }
        let eventIds = Set(graph.nodes.filter { $0.kind == "event" }.map(\.id))
        var all: [GraphEvent] = []
        for node in graph.nodes where node.kind == "event" {
            let facts = graph.edges.filter { $0.source == node.id || $0.target == node.id }
            var seen = Set<String>()
            var people: [GraphNode] = []
            for id in facts.flatMap({ [$0.source, $0.target] }) where id != node.id && !eventIds.contains(id) {
                guard seen.insert(id).inserted, let person = byId[id], !person.is_contact else { continue }
                people.append(person)
            }
            let date = facts.compactMap { $0.valid_at.flatMap(GraphDates.parse) }.max()
            let current = facts.isEmpty || facts.contains { $0.current }
            all.append(GraphEvent(node: node, facts: facts, date: date, current: current, people: people))
        }
        events = all.sorted(by: GraphEvent.newestFirst)
        let ranked = all.sorted(by: GraphEvent.moreImportant)
        highlights = Array(ranked.prefix(ringLimit)).sorted(by: GraphEvent.newestFirst)
        looseFacts = graph.edges.filter { !eventIds.contains($0.source) && !eventIds.contains($0.target) }
    }

    /// 최근 순으로 늘어선 사건을 달마다 묶는다. 시점이 없는 사건은 "날짜 모름"으로.
    static func months(_ events: [GraphEvent]) -> [MonthGroup] {
        var result: [MonthGroup] = []
        for event in events {
            let title = event.date.map(GraphDates.month) ?? "날짜 모름"
            if let last = result.indices.last, result[last].title == title {
                result[last].events.append(event)
            } else {
                result.append(MonthGroup(title: title, events: [event]))
            }
        }
        return result
    }
}

enum GraphDates {
    static func parse(_ iso: String) -> Date? {
        let formatter = ISO8601DateFormatter()
        formatter.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        if let date = formatter.date(from: iso) { return date }
        formatter.formatOptions = [.withInternetDateTime]
        return formatter.date(from: iso)
    }

    static func month(_ date: Date) -> String { format("yyyy년 M월", date) }
    static func short(_ date: Date) -> String { format("M/d", date) }

    private static func format(_ pattern: String, _ date: Date) -> String {
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "ko_KR")
        formatter.timeZone = TimeZone(identifier: "Asia/Seoul")
        formatter.dateFormat = pattern
        return formatter.string(from: date)
    }
}

/// 고리 위 자리. 12시 방향에서 시계 방향으로 고르게 놓는다. 좌표는 0~1.
enum RingLayout {
    static let radiusX = 0.34
    static let radiusY = 0.34

    static func point(_ index: Int, of count: Int) -> CGPoint {
        guard count > 0 else { return CGPoint(x: 0.5, y: 0.5) }
        let angle = -Double.pi / 2 + 2 * Double.pi * Double(index) / Double(count)
        return CGPoint(x: 0.5 + radiusX * cos(angle), y: 0.5 + radiusY * sin(angle))
    }
}

// MARK: - 화면

/// 상대 한 명과 있었던 일: 위에는 중요한 사건 고리(누르면 그 일의 자세한 내용), 아래에는 달별 타임라인.
struct ContactGraphView: View {
    let contact: Contact
    @EnvironmentObject private var session: Session
    @StateObject private var run = Runner()
    @State private var graph: ContactGraph?
    @State private var selected: String?
    @State private var filter: EventKind?
    @State private var expanded: Set<String> = []

    var body: some View {
        Form {
            if let graph {
                if !graph.enabled {
                    GraphEmptyState(systemImage: "point.3.connected.trianglepath.dotted",
                                    text: "아직 기억하고 있는 일이 없어요. 이 서버는 지난 일 정리 기능을 쓰지 않아요.")
                } else if graph.nodes.isEmpty {
                    GraphEmptyState(systemImage: "point.3.connected.trianglepath.dotted",
                                    text: "아직 \(contact.alias)와(과) 있었던 일을 정리한 게 없어요. 예전 대화를 올리면 정리해 드려요. 대화 속 이름이 상대 별칭과 같아야 이 상대의 일로 묶여요.")
                } else {
                    content(GraphSummary(graph), graph: graph)
                }
            }
        }
        .screenBackground()
        .tint(Theme.accent)
        .status(run)
        .navigationTitle("\(contact.alias)와(과) 있었던 일")
        .navigationBarTitleDisplayMode(.inline)
        .task { run { try await load() } }
        .refreshable { try? await load() }
    }

    @ViewBuilder
    private func content(_ summary: GraphSummary, graph: ContactGraph) -> some View {
        if !summary.events.isEmpty {
            Section {
                GraphStats(events: summary.events)
                    .listRowInsets(EdgeInsets())
                    .listRowBackground(Color.clear)
            }
            Section {
                HighlightRing(contact: contact.alias, events: summary.highlights, selected: $selected)
                    .frame(height: GraphMetrics.ringHeight)
                    .listRowInsets(EdgeInsets())
            } footer: {
                VStack(alignment: .leading, spacing: Theme.Space.xs) {
                    Text("색은 일의 종류, 크기는 중요도, 점선은 지난 일이에요. 동그라미를 누르면 자세히 보여요.")
                    if summary.events.count > summary.highlights.count {
                        Text("중요한 일 \(summary.highlights.count)개만 그렸어요. 나머지 \(summary.events.count - summary.highlights.count)개는 아래 목록에 있어요.")
                    }
                }
                .font(.footnote).foregroundStyle(Theme.muted)
            }
            .listRowBackground(Theme.surface)
            if let event = summary.highlights.first(where: { $0.id == selected }) {
                Section {
                    EventDetail(event: event, caption: { caption($0, in: graph) })
                        .listRowInsets(EdgeInsets())
                        .listRowBackground(Color.clear)
                }
            }
            Section {
                KindFilter(events: summary.events, filter: $filter)
                    .listRowInsets(EdgeInsets())
                    .listRowBackground(Color.clear)
            }
            let shown = summary.events.filter { filter == nil || $0.kind == filter }
            ForEach(GraphSummary.months(shown)) { month in
                Section(month.title) {
                    ForEach(month.events) { event in
                        EventRow(event: event, expanded: expanded.contains(event.id),
                                 caption: { caption($0, in: graph) })
                            .onTapGesture {
                                if expanded.contains(event.id) { expanded.remove(event.id) } else { expanded.insert(event.id) }
                            }
                    }
                }
                .listRowBackground(Theme.surface)
            }
        }
        if !summary.looseFacts.isEmpty {
            Section("사람 사이에 기억하고 있는 것 \(summary.looseFacts.count)건") {
                ForEach(summary.looseFacts) { edge in
                    FactLine(edge: edge, caption: caption(edge, in: graph))
                }
            }
            .listRowBackground(Theme.surface)
        }
    }

    private func load() async throws {
        guard let api = session.api else { return }
        graph = try await api.graph(contact: contact.id)
        selected = nil
        expanded = []
    }

    private func caption(_ edge: GraphEdge, in graph: ContactGraph) -> String {
        let name = { (id: String) in graph.nodes.first { $0.id == id }?.name ?? "?" }
        var parts = ["\(name(edge.source)) → \(name(edge.target))"]
        if let when = edge.valid_at { parts.append(Labels.date(when)) }
        return parts.joined(separator: " · ")
    }
}

// MARK: - 이 파일 안에서만 쓰는 조각

/// 그림에만 쓰는 크기. Theme에 없는 값이라 여기 둔다.
private enum GraphMetrics {
    static let ringHeight: CGFloat = 310
    static let contactSize: CGFloat = 60
    static let bubbleBase: CGFloat = 26
    static let bubblePerImportance: CGFloat = 2
    static let labelWidth: CGFloat = 84
    static let lineWidth: CGFloat = 1.5
    static let selectedLine: CGFloat = 2.5
    static let dash: [CGFloat] = [4, 4]
    static let guideDash: [CGFloat] = [2, 5]
    static let bend: CGFloat = 0.12
    static let barWidth: CGFloat = 4
    static let personSize: CGFloat = 22
    static let peopleShown = 4
    static let dot: CGFloat = 8
}

/// 빈 상태: 큰 기호와 한 줄 안내.
private struct GraphEmptyState: View {
    let systemImage: String
    let text: String

    var body: some View {
        VStack(spacing: Theme.Space.l) {
            Image(systemName: systemImage).font(.largeTitle).imageScale(.large)
                .foregroundStyle(Theme.muted).accessibilityHidden(true)
            Text(text).font(.body).foregroundStyle(Theme.ink2).multilineTextAlignment(.center)
        }
        .frame(maxWidth: .infinity)
        .padding(.vertical, Theme.Space.xxxl)
        .listRowBackground(Color.clear)
        .listRowSeparator(.hidden)
    }
}

/// 맨 위 숫자 셋: 함께한 일 · 지난 일 · 갈등.
private struct GraphStats: View {
    let events: [GraphEvent]

    var body: some View {
        HStack(spacing: Theme.Space.s) {
            box("\(events.count)", "함께한 일", Theme.ink)
            box("\(events.filter { !$0.current }.count)", "지난 일", Theme.muted)
            box("\(events.filter { $0.kind == .conflict }.count)", "갈등", Theme.bad)
        }
    }

    private func box(_ value: String, _ label: String, _ color: Color) -> some View {
        VStack(alignment: .leading, spacing: Theme.Space.xs) {
            Text(value).font(.title3.bold()).foregroundStyle(color)
            Text(label).font(.caption).foregroundStyle(Theme.muted)
        }
        .card(padding: Theme.Space.m)
        .accessibilityElement(children: .combine)
    }
}

/// 상대를 가운데 두고 중요한 사건을 고리에 놓은 그림.
private struct HighlightRing: View {
    let contact: String
    let events: [GraphEvent]
    @Binding var selected: String?

    var body: some View {
        GeometryReader { geometry in
            ZStack {
                Canvas { context, size in draw(in: &context, size: size) }
                ContactBubble(name: contact).position(Self.center(geometry.size))
                ForEach(Array(events.enumerated()), id: \.element.id) { index, event in
                    bubble(event, at: place(index, in: geometry.size))
                }
            }
        }
    }

    private func bubble(_ event: GraphEvent, at point: CGPoint) -> some View {
        let isSelected = selected == event.id
        return EventBubble(event: event, selected: isSelected, dimmed: selected != nil && !isSelected)
            .position(point)
            .onTapGesture { selected = isSelected ? nil : event.id }
    }

    private static func center(_ size: CGSize) -> CGPoint {
        CGPoint(x: size.width / 2, y: size.height / 2)
    }

    private func place(_ index: Int, in size: CGSize) -> CGPoint {
        let unit = RingLayout.point(index, of: events.count)
        return CGPoint(x: unit.x * size.width, y: unit.y * size.height)
    }

    private func draw(in context: inout GraphicsContext, size: CGSize) {
        let rx: CGFloat = size.width * CGFloat(RingLayout.radiusX)
        let ry: CGFloat = size.height * CGFloat(RingLayout.radiusY)
        let guide = CGRect(x: size.width / 2 - rx, y: size.height / 2 - ry, width: rx * 2, height: ry * 2)
        context.stroke(Path(ellipseIn: guide), with: .color(Theme.line),
                       style: StrokeStyle(lineWidth: 1, dash: GraphMetrics.guideDash))
        let center = Self.center(size)
        for (index, event) in events.enumerated() {
            let end = place(index, in: size)
            context.stroke(curve(from: center, to: end), with: .color(event.kind.color.opacity(lineOpacity(event))),
                           style: lineStyle(event))
        }
    }

    /// 살짝 휜 선: 가운데에서 바깥으로 퍼지는 느낌을 준다.
    private func curve(from start: CGPoint, to end: CGPoint) -> Path {
        let bend: CGFloat = GraphMetrics.bend
        let midX: CGFloat = (start.x + end.x) / 2
        let midY: CGFloat = (start.y + end.y) / 2
        let control = CGPoint(x: midX + (end.y - start.y) * bend, y: midY - (end.x - start.x) * bend)
        var path = Path()
        path.move(to: start)
        path.addQuadCurve(to: end, control: control)
        return path
    }

    private func lineOpacity(_ event: GraphEvent) -> Double {
        if selected == event.id { return 0.9 }
        if selected != nil { return 0.12 }
        return event.current ? 0.45 : 0.25
    }

    private func lineStyle(_ event: GraphEvent) -> StrokeStyle {
        let width: CGFloat
        if selected == event.id {
            width = GraphMetrics.selectedLine
        } else {
            width = GraphMetrics.lineWidth * (0.6 + CGFloat(event.importance) / 10)
        }
        return StrokeStyle(lineWidth: width, lineCap: .round, dash: event.current ? [] : GraphMetrics.dash)
    }
}

private struct ContactBubble: View {
    let name: String

    var body: some View {
        Circle().fill(Theme.accent)
            .frame(width: GraphMetrics.contactSize, height: GraphMetrics.contactSize)
            .overlay {
                Text(String(name.prefix(1))).font(.title3.bold()).foregroundStyle(Theme.accentInk)
            }
            .overlay {
                Text(name).font(.caption.bold()).foregroundStyle(Theme.ink).lineLimit(1)
                    .frame(width: GraphMetrics.labelWidth * 1.5)
                    .offset(y: GraphMetrics.contactSize / 2 + Theme.Space.m)
            }
            .accessibilityElement(children: .ignore)
            .accessibilityLabel("상대 \(name)")
    }
}

private struct EventBubble: View {
    let event: GraphEvent
    let selected: Bool
    let dimmed: Bool

    var body: some View {
        let level = CGFloat(min(max(event.importance, 1), 10))
        let size: CGFloat = GraphMetrics.bubbleBase + GraphMetrics.bubblePerImportance * level
        let color = event.kind.color
        ZStack {
            Circle().fill(selected ? color : Theme.surface)
            Circle().strokeBorder(color, lineWidth: selected ? 0 : 2)
            Text(event.kind.label).font(.caption2.bold()).foregroundStyle(selected ? Theme.surface : color)
        }
        .frame(width: size, height: size)
        .overlay {
            Text(event.node.name).font(.caption2).fontWeight(selected ? .bold : .medium)
                .foregroundStyle(Theme.ink2).lineLimit(1)
                .frame(width: GraphMetrics.labelWidth)
                .offset(y: size / 2 + Theme.Space.m)
        }
        .opacity(dimmed ? 0.35 : event.current ? 1 : 0.6)
        .frame(width: max(size, Theme.minTouch), height: max(size, Theme.minTouch))
        .contentShape(Rectangle())
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("\(event.kind.label) \(event.node.name)")
        .accessibilityAddTraits(selected ? [.isButton, .isSelected] : .isButton)
    }
}

/// 사건 종류 꼬리표: 종류 색의 옅은 면에 기호와 이름.
private struct KindTag: View {
    let kind: EventKind

    var body: some View {
        HStack(spacing: Theme.Space.xs) {
            Image(systemName: kind.systemImage)
            Text(kind.label)
        }
        .font(.caption.weight(.medium))
        .foregroundStyle(kind.color)
        .padding(.horizontal, Theme.Space.s).padding(.vertical, Theme.Space.xs / 2)
        .background(kind.color.opacity(0.12), in: Capsule())
    }
}

/// 사람 한 명: 이름 첫 글자 동그라미.
private struct PersonDot: View {
    let name: String

    var body: some View {
        Text(String(name.prefix(1))).font(.caption2.weight(.semibold)).foregroundStyle(Theme.ink2)
            .frame(width: GraphMetrics.personSize, height: GraphMetrics.personSize)
            .background(Theme.surface2, in: Circle())
            .overlay { Circle().strokeBorder(Theme.line, lineWidth: 1) }
            .accessibilityLabel(name)
    }
}

private struct PeopleRow: View {
    let people: [GraphNode]

    var body: some View {
        HStack(spacing: Theme.Space.xs) {
            ForEach(people.prefix(GraphMetrics.peopleShown)) { PersonDot(name: $0.name) }
            if people.count > GraphMetrics.peopleShown {
                Text("+\(people.count - GraphMetrics.peopleShown)").font(.caption2).foregroundStyle(Theme.muted)
            }
        }
    }
}

/// 고리에서 고른 사건: 요약, 함께 나온 사람, 사실 전부.
private struct EventDetail: View {
    let event: GraphEvent
    let caption: (GraphEdge) -> String

    var body: some View {
        VStack(alignment: .leading, spacing: Theme.Space.s) {
            HStack(spacing: Theme.Space.s) {
                KindTag(kind: event.kind)
                Text(event.node.name).font(.headline).foregroundStyle(Theme.ink)
                if !event.current { Tag(text: "지난 일", systemImage: "clock.arrow.circlepath") }
            }
            if !event.node.summary.isEmpty {
                Text(event.node.summary).font(.subheadline).foregroundStyle(Theme.ink2)
            }
            if !event.people.isEmpty {
                HStack(spacing: Theme.Space.s) {
                    PeopleRow(people: event.people)
                    Text(event.people.map(\.name).joined(separator: ", ")).font(.caption).foregroundStyle(Theme.muted)
                        .lineLimit(1)
                }
            }
            ForEach(event.facts) { edge in
                FactLine(edge: edge, caption: caption(edge))
            }
        }
        .card(fill: Theme.accentSoft)
    }
}

/// 타임라인 한 줄: 왼쪽 색 막대, 종류·이름·날짜, 한 줄 요약, 사람. 누르면 사실이 펼쳐진다.
private struct EventRow: View {
    let event: GraphEvent
    let expanded: Bool
    let caption: (GraphEdge) -> String

    var body: some View {
        HStack(alignment: .top, spacing: Theme.Space.m) {
            Capsule().fill(event.kind.color.opacity(event.current ? 1 : 0.4))
                .frame(width: GraphMetrics.barWidth)
            VStack(alignment: .leading, spacing: Theme.Space.xs) {
                HStack(spacing: Theme.Space.s) {
                    KindTag(kind: event.kind)
                    Text(event.node.name).font(.subheadline.weight(.semibold))
                        .foregroundStyle(event.current ? Theme.ink : Theme.muted).lineLimit(2)
                    Spacer(minLength: 0)
                    if let date = event.date {
                        Text(GraphDates.short(date)).font(.caption).foregroundStyle(Theme.muted)
                    }
                }
                if let headline = event.headline {
                    Text(headline).font(.footnote).foregroundStyle(Theme.ink2).lineLimit(expanded ? nil : 2)
                }
                if !event.current || !event.people.isEmpty {
                    HStack(spacing: Theme.Space.s) {
                        if !event.current { Tag(text: "지난 일", systemImage: "clock.arrow.circlepath") }
                        PeopleRow(people: event.people)
                    }
                }
                if expanded {
                    ForEach(event.facts) { edge in
                        FactLine(edge: edge, caption: caption(edge))
                    }
                }
            }
        }
        .padding(.vertical, Theme.Space.xs)
        .fixedSize(horizontal: false, vertical: true)
        .contentShape(Rectangle())
        .accessibilityElement(children: .combine)
        .accessibilityHint(expanded ? "누르면 접혀요" : "누르면 기억하는 사실이 펼쳐져요")
    }
}

private struct FactLine: View {
    let edge: GraphEdge
    let caption: String

    var body: some View {
        VStack(alignment: .leading, spacing: Theme.Space.xs / 2) {
            Text(edge.fact).font(.footnote).foregroundStyle(edge.current ? Theme.ink : Theme.muted)
            Text(caption).font(.caption2).foregroundStyle(Theme.muted)
        }
        .padding(.vertical, Theme.Space.xs / 2)
        .accessibilityElement(children: .combine)
    }
}

/// 타임라인 종류 거르기: 전체 + 있는 종류만, 개수와 함께.
private struct KindFilter: View {
    let events: [GraphEvent]
    @Binding var filter: EventKind?

    var body: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: Theme.Space.s) {
                chip(nil, "전체 \(events.count)")
                ForEach(EventKind.allCases.filter { kind in events.contains { $0.kind == kind } }) { kind in
                    chip(kind, "\(kind.label) \(events.filter { $0.kind == kind }.count)")
                }
            }
            .padding(.horizontal, Theme.Space.xs)
        }
    }

    private func chip(_ kind: EventKind?, _ text: String) -> some View {
        let on = filter == kind
        return Button { filter = kind } label: {
            HStack(spacing: Theme.Space.xs) {
                if let kind {
                    Circle().fill(kind.color).frame(width: GraphMetrics.dot, height: GraphMetrics.dot)
                }
                Text(text)
            }
            .font(.footnote.weight(.medium))
            .foregroundStyle(on ? Theme.surface : Theme.ink2)
            .padding(.horizontal, Theme.Space.m).padding(.vertical, Theme.Space.s)
            .background(on ? Theme.ink : Theme.surface, in: Capsule())
            .overlay { Capsule().strokeBorder(Theme.line, lineWidth: on ? 0 : 1) }
        }
        .buttonStyle(.plain)
        .accessibilityAddTraits(on ? .isSelected : [])
    }
}
