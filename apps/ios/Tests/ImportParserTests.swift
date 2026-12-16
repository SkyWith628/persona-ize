import XCTest
@testable import PersonaIze

final class ImportParserTests: XCTestCase {
    func testLinesGetIdsKoreanTimeAndSpeakerRoles() throws {
        let text = """
        2026-10-05 09:25 | 박지현 | 민수씨, 개편은 언제까지 가능해요?

        2026-10-05 09:31 | 김민수 | 다음 주 수요일까지는 가능합니다. | 확인 부탁드립니다
        """
        let payload = try ImportParser.parse(text, me: "김민수", contact: "박지현")

        XCTAssertEqual(payload.speaker_map, ["박지현": "contact", "김민수": "me"])
        XCTAssertEqual(payload.messages.map(\.id), ["m01", "m03"])
        XCTAssertEqual(payload.messages[0].sent_at, "2026-10-05T09:25:00+09:00")
        XCTAssertEqual(payload.messages[1].text, "다음 주 수요일까지는 가능합니다. | 확인 부탁드립니다")
    }

    func testRoleKeywordsNeedNoSpeakerMap() throws {
        let payload = try ImportParser.parse("2026-10-05 09:25 | me | 넵\n2026-10-05 09:26 | contact | 네", me: "", contact: "박지현")

        XCTAssertEqual(payload.speaker_map, [:])
        XCTAssertEqual(payload.messages.map(\.speaker), ["me", "contact"])
    }

    func testTimestampKeepsExplicitZoneAndSeconds() {
        XCTAssertEqual(ImportParser.timestamp("2026-10-05 09:25:30"), "2026-10-05T09:25:30+09:00")
        XCTAssertEqual(ImportParser.timestamp("2026-10-05T00:25:00Z"), "2026-10-05T00:25:00Z")
        XCTAssertEqual(ImportParser.timestamp("2026-10-05 09:25+02:00"), "2026-10-05T09:25+02:00")
    }

    func testMalformedLineReportsItsNumber() {
        XCTAssertThrowsError(try ImportParser.parse("2026-10-05 09:25 | me | 넵\n형식 아님", me: "", contact: "박지현")) {
            XCTAssertTrue($0.localizedDescription.hasPrefix("2번째 줄"))
        }
    }

    func testRolesFollowServerSuggestionWhenMyNameIsBlank() throws {
        let speakers = [ImportPreview.Speaker(name: "김민수", count: 6, suggested_role: "me"),
                        ImportPreview.Speaker(name: "박지현", count: 5, suggested_role: "contact")]

        XCTAssertEqual(try ImportParser.roles(for: speakers, me: ""), ["김민수": "me", "박지현": "contact"])
    }

    func testRolesUseMyNameOverServerSuggestion() throws {
        let speakers = [ImportPreview.Speaker(name: "김민수", count: 6, suggested_role: nil),
                        ImportPreview.Speaker(name: "박지현", count: 5, suggested_role: "me"),
                        ImportPreview.Speaker(name: "최유진", count: 1, suggested_role: nil)]

        XCTAssertEqual(try ImportParser.roles(for: speakers, me: "김민수", contact: ["박지현"]),
                       ["김민수": "me", "박지현": "contact", "최유진": "skip"])
    }

    func testRolesNeedSomeoneToBeMe() {
        let speakers = [ImportPreview.Speaker(name: "김민수", count: 6, suggested_role: nil),
                        ImportPreview.Speaker(name: "박지현", count: 5, suggested_role: nil)]

        XCTAssertThrowsError(try ImportParser.roles(for: speakers, me: "")) {
            XCTAssertTrue($0.localizedDescription.contains("김민수, 박지현"))
        }
        XCTAssertThrowsError(try ImportParser.roles(for: speakers, me: "민수")) {
            XCTAssertTrue($0.localizedDescription.hasPrefix("‘민수’"))
        }
        XCTAssertThrowsError(try ImportParser.roles(for: [], me: "김민수"))
    }

    func testGroupChatKeepsOnlyThisContactAndSkipsTheRest() throws {
        let speakers = [ImportPreview.Speaker(name: "김민수", count: 6, suggested_role: nil),
                        ImportPreview.Speaker(name: "박지현", count: 5, suggested_role: nil),
                        ImportPreview.Speaker(name: "최유진", count: 1, suggested_role: nil)]

        XCTAssertEqual(try ImportParser.roles(for: speakers, me: "김민수", contact: ["", "박지현"].filter { !$0.isEmpty }),
                       ["김민수": "me", "박지현": "contact", "최유진": "skip"])
        // 적어 준 이름이 별칭보다 먼저다.
        XCTAssertEqual(try ImportParser.roles(for: speakers, me: "김민수", contact: ["최유진", "박지현"]),
                       ["김민수": "me", "박지현": "skip", "최유진": "contact"])
    }

    func testGroupChatNeedsToKnowWhichSpeakerIsThisContact() {
        let speakers = [ImportPreview.Speaker(name: "김민수", count: 6, suggested_role: "me"),
                        ImportPreview.Speaker(name: "박지현", count: 5, suggested_role: nil),
                        ImportPreview.Speaker(name: "최유진", count: 1, suggested_role: nil)]

        XCTAssertThrowsError(try ImportParser.roles(for: speakers, me: "", contact: ["팀장님"])) {
            XCTAssertTrue($0.localizedDescription.contains("상대 이름"))
            XCTAssertTrue($0.localizedDescription.contains("김민수, 박지현, 최유진"))
        }
        // 내 이름은 상대가 될 수 없다.
        XCTAssertThrowsError(try ImportParser.roles(for: speakers, me: "", contact: ["김민수"]))
    }

    func testEmptyInputIsRejected() {
        XCTAssertThrowsError(try ImportParser.parse(" \n ", me: "", contact: "박지현"))
    }

    func testJsonArrayPassesThroughWithSpeakerMap() throws {
        let json = #"[{"id":"x1","speaker":"김민수","sent_at":"2026-10-05T09:25:00+09:00","text":"넵"}]"#
        let payload = try ImportParser.parse(json, me: "김민수", contact: "박지현")

        XCTAssertEqual(payload.messages, [ImportMessage(id: "x1", speaker: "김민수", sent_at: "2026-10-05T09:25:00+09:00", text: "넵")])
        XCTAssertEqual(payload.speaker_map, ["김민수": "me", "박지현": "contact"])
        XCTAssertThrowsError(try ImportParser.parse("[{\"id\":1}]", me: "", contact: "박지현"))
    }
}

@MainActor
final class APITests: XCTestCase {
    func testServerMustBePlainHttpsOrigin() {
        XCTAssertNoThrow(try API(server: " https://example.test "))
        for bad in ["http://example.test", "example.test", "https://user:pw@example.test", "https://example.test/?a=1", ""] {
            XCTAssertThrowsError(try API(server: bad), bad)
        }
    }

    func testFailureMessagePrefersServerMessageThenValidationDetail() {
        XCTAssertEqual(API.failureMessage(Data(#"{"code":"conflict","message":"버전이 다릅니다."}"#.utf8), status: 409), "버전이 다릅니다.")
        XCTAssertEqual(API.failureMessage(Data(#"{"detail":[{"msg":"too short"}]}"#.utf8), status: 422), "입력을 확인해 주세요: too short")
        XCTAssertEqual(API.failureMessage(Data(), status: 401), "로그인이 만료됐어요. 다시 로그인해 주세요.")
        XCTAssertEqual(API.failureMessage(Data("<html>".utf8), status: 502), "서버 응답을 확인해 주세요.")
    }
}

final class GraphSummaryTests: XCTestCase {
    private func person(_ id: String, contact: Bool = false) -> GraphNode {
        GraphNode(id: id, name: id, kind: "person", summary: "", event_type: nil, is_contact: contact)
    }

    private func event(_ id: String, type: String? = "request", importance: Int? = nil) -> GraphNode {
        GraphNode(id: id, name: id, kind: "event", summary: "", event_type: type, is_contact: false,
                  importance: importance)
    }

    private func edge(_ source: String, _ target: String, at: String? = nil, current: Bool = true) -> GraphEdge {
        GraphEdge(id: source + target, source: source, target: target, fact: source + "-" + target,
                  valid_at: at, current: current)
    }

    func testEventsCollectFactsPeopleAndDates() {
        let graph = ContactGraph(enabled: true, center_id: "c",
                                 nodes: [person("c", contact: true), person("me"), person("kim"), event("e1")],
                                 edges: [edge("c", "e1", at: "2026-11-01T00:00:00Z"),
                                         edge("kim", "e1", at: "2026-12-15T01:00:00.000Z", current: false),
                                         edge("me", "c")])
        let summary = GraphSummary(graph)
        XCTAssertEqual(summary.events.map(\.id), ["e1"])
        let e1 = summary.events[0]
        XCTAssertEqual(e1.facts.count, 2)
        XCTAssertEqual(e1.people.map(\.id), ["kim"], "상대 본인은 사람 목록에서 뺀다")
        XCTAssertEqual(e1.date, GraphDates.parse("2026-12-15T01:00:00Z"), "가장 늦은 시점")
        XCTAssertTrue(e1.current, "유효한 사실이 하나라도 있으면 지금도 유효")
        XCTAssertEqual(e1.kind, .request)
        XCTAssertEqual(summary.looseFacts.map(\.id), ["mec"], "사건에 안 닿은 사실은 따로")
    }

    func testRingKeepsMostImportantEventsNewestFirst() {
        let nodes = [person("c", contact: true)] + (1...9).map { event("e\($0)", importance: $0) }
        let edges = (1...9).map { edge("c", "e\($0)", at: "2026-12-0\($0)T00:00:00Z") }
        let summary = GraphSummary(ContactGraph(enabled: true, center_id: "c", nodes: nodes, edges: edges), ringLimit: 3)
        XCTAssertEqual(summary.highlights.map(\.id), ["e9", "e8", "e7"])
        XCTAssertEqual(summary.events.count, 9)
        XCTAssertEqual(summary.events.first?.id, "e9")
    }

    func testMonthsGroupInOrderAndUnknownDatesLast() {
        let nodes = [person("c", contact: true), event("dec"), event("dec2"), event("nov"), event("none")]
        let edges = [edge("c", "dec", at: "2026-12-10T00:00:00Z"), edge("c", "dec2", at: "2026-12-01T00:00:00Z"),
                     edge("c", "nov", at: "2026-11-20T00:00:00Z"), edge("c", "none")]
        let summary = GraphSummary(ContactGraph(enabled: true, center_id: "c", nodes: nodes, edges: edges))
        let months = GraphSummary.months(summary.events)
        XCTAssertEqual(months.map(\.title), ["2026년 12월", "2026년 11월", "날짜 모름"])
        XCTAssertEqual(months[0].events.map(\.id), ["dec", "dec2"])
    }

    func testUnknownEventTypeIsOther() {
        XCTAssertEqual(EventKind("whatever"), .other)
        XCTAssertEqual(EventKind(nil), .other)
        XCTAssertEqual(EventKind("promise"), .promise)
    }

    func testRingPointsAreDistinctAndInside() {
        let points = (0..<7).map { RingLayout.point($0, of: 7) }
        XCTAssertEqual(Set(points.map { "\($0.x),\($0.y)" }).count, 7)
        XCTAssertEqual(points[0].x, 0.5, accuracy: 1e-9, "첫 사건은 12시 방향")
        XCTAssertTrue(points.allSatisfy { (0.1...0.9).contains($0.x) && (0.1...0.9).contains($0.y) })
    }
}

final class TelegramImportTests: XCTestCase {
    private let export = #"""
    {"name":"박지현","type":"personal_chat","messages":[
      {"id":1,"type":"service","date":"2026-10-05T09:00:00","action":"phone_call"},
      {"id":2,"type":"message","date":"2026-10-05T09:25:00","date_unixtime":"1791159900","from":"박지현","text":"개편은 언제까지 가능해요?"},
      {"id":3,"type":"message","date":"2026-10-05T09:31:00","from":"김민수","text":["다음 주 ",{"type":"bold","text":"수요일"},"까지 가능합니다."]},
      {"id":4,"type":"message","date":"2026-10-05T09:32:00","from":"김민수","text":""}
    ]}
    """#

    func testTelegramExportKeepsPlainMessagesAndJoinsTextParts() throws {
        let payload = try ImportParser.parse(export, me: "김민수", contact: "박지현")

        XCTAssertEqual(payload.messages.map(\.id), ["tg2", "tg3"])
        XCTAssertEqual(payload.messages[0].sent_at, "2026-10-05T00:25:00Z")
        XCTAssertEqual(payload.messages[1].sent_at, "2026-10-05T09:31:00+09:00")
        XCTAssertEqual(payload.messages[1].text, "다음 주 수요일까지 가능합니다.")
        XCTAssertEqual(payload.speaker_map, ["박지현": "contact", "김민수": "me"])
    }

    func testTelegramExportNeedsMyDisplayName() {
        XCTAssertThrowsError(try ImportParser.parse(export, me: "", contact: "박지현"))
        XCTAssertThrowsError(try ImportParser.parse(export, me: "민수", contact: "박지현")) {
            XCTAssertTrue($0.localizedDescription.contains("김민수"))
        }
        XCTAssertThrowsError(try ImportParser.parse(#"{"messages":[]}"#, me: "김민수", contact: "박지현"))
    }
}

final class RecentsTests: XCTestCase {
    private func contact(_ id: String) -> Contact {
        Contact(id: id, alias: id, relationship_type: "friend", persona_version: 1)
    }

    func testPushKeepsNewestFirstWithoutDuplicatesUpToThree() {
        var stored = ""
        for id in ["a", "b", "a", "c", "d"] { stored = Recents.push(id, onto: stored) }
        XCTAssertEqual(stored, "d,c,a")
        XCTAssertEqual(Recents.push("", onto: stored), stored)
    }

    func testPickSkipsDeletedContactsAndFillsFromList() {
        let contacts = ["a", "b", "c", "d"].map(contact)
        XCTAssertEqual(Recents.pick(stored: "x,c", contacts: contacts).map(\.id), ["c", "a", "b"])
        XCTAssertEqual(Recents.pick(stored: "", contacts: Array(contacts.prefix(2))).map(\.id), ["a", "b"])
    }

    func testChipsShowTheSelectedContactEvenWhenItIsNotRecent() {
        let contacts = ["a", "b", "c", "d", "e"].map(contact)
        let recents = Recents.pick(stored: "a,b,c", contacts: contacts)
        // 최근 목록에 있는 상대를 고르면 칩 줄은 그대로다.
        XCTAssertEqual(Recents.chips(recents: recents, selected: "b", contacts: contacts).map(\.id), ["a", "b", "c"])
        // 메뉴에서 고른 상대는 맨 앞 칩이 되고, 칩 수는 늘지 않는다.
        XCTAssertEqual(Recents.chips(recents: recents, selected: "e", contacts: contacts).map(\.id), ["e", "a", "b"])
        // 없는 상대·빈 값은 최근 목록을 그대로 둔다.
        XCTAssertEqual(Recents.chips(recents: recents, selected: "x", contacts: contacts).map(\.id), ["a", "b", "c"])
        XCTAssertEqual(Recents.chips(recents: [], selected: "", contacts: []).map(\.id), [])
    }

    func testDateIsWrittenInKoreanRegardlessOfDeviceLanguage() {
        let text = Labels.date("2026-11-18T02:05:00Z")
        XCTAssertTrue(text.contains("2026년") && text.contains("11월"), text)
        XCTAssertTrue(text.contains("오전") || text.contains("오후"), text)
        // 읽을 수 없는 값은 앞부분을 그대로 보인다.
        XCTAssertEqual(Labels.date("2026-11-18 soon"), "2026-11-18 soon")
    }

    func testViolationAndStepLabels() {
        XCTAssertEqual(Labels.violation("preserve_missing"), "지켜야 할 내용이 빠졌어요")
        XCTAssertEqual(Labels.violation("new_kind"), "검증을 통과하지 못했어요")
        XCTAssertEqual(Labels.step(Labels.formality, 5), "매우 정중")
        XCTAssertEqual(Labels.step(Labels.formality, 9), "매우 정중")
        XCTAssertEqual(Labels.step(Labels.formality, 0), "반말·캐주얼")
    }
}

final class KeyboardLinkTests: XCTestCase {
    private func link(selected: String = "b", recents: [String] = []) -> KeyboardLink {
        KeyboardLink(server: "https://example.test", token: "tok-1",
                     contacts: [.init(id: "a", alias: "A", ready: false), .init(id: "b", alias: "B", ready: true),
                                .init(id: "c", alias: "C", ready: true)],
                     selected: selected, recents: recents)
    }

    func testCurrentFallsBackToFirstContactWithPersona() {
        XCTAssertEqual(link().current?.id, "b")
        XCTAssertEqual(link(selected: "a").current?.id, "b", "페르소나 없는 상대는 고른 상태로 두지 않는다")
        XCTAssertEqual(link(selected: "gone").current?.id, "b")
        XCTAssertNil(KeyboardLink(server: "", token: "", contacts: [], selected: "", recents: []).current)
    }

    func testChooseRemembersUpToThreeRecentsAndOrdersThemFirst() {
        var value = link(recents: ["a", "gone", "c"])
        value.choose("c")
        XCTAssertEqual(value.selected, "c")
        XCTAssertEqual(value.recents, ["c", "a", "gone"])
        XCTAssertEqual(value.ordered.map(\.id), ["c", "a", "b"])
    }

    func testLinkSurvivesEncoding() throws {
        let value = link(recents: ["c"])
        XCTAssertEqual(try JSONDecoder().decode(KeyboardLink.self, from: JSONEncoder().encode(value)), value)
    }

    func testRequestCarriesBearerTokenAndIdempotencyKey() throws {
        let key = UUID()
        let post = try KeyboardClient(link: link()).request("POST", "v1/rewrites", body: ["draft_text": "넵"], key: key)
        XCTAssertEqual(post.url?.absoluteString, "https://example.test/v1/rewrites")
        XCTAssertEqual(post.value(forHTTPHeaderField: "Authorization"), "Bearer tok-1")
        XCTAssertEqual(post.value(forHTTPHeaderField: "Idempotency-Key"), key.uuidString)
        // Bearer 인증에는 쿠키도 CSRF 헤더도 싣지 않는다.
        XCTAssertNil(post.value(forHTTPHeaderField: "Cookie"))
        XCTAssertNil(post.value(forHTTPHeaderField: "X-CSRF-Token"))

        let get = try KeyboardClient(link: link()).request("GET", "v1/usage")
        XCTAssertEqual(get.value(forHTTPHeaderField: "Authorization"), "Bearer tok-1")
        var plain = link()
        plain.server = "http://example.test"
        XCTAssertThrowsError(try KeyboardClient(link: plain).request("GET", "v1/usage"), "HTTPS가 아니면 토큰을 보내지 않는다")
    }

    func testOldCookieLinkFileIsNotRead() {
        // 쿠키·CSRF 시절의 파일은 읽지 않는다 — 키보드는 "앱에서 로그인"을 안내하고, 앱이 로그인하면 새로 쓴다.
        let old = Data(#"{"server":"https://example.test","cookie":"c","csrf":"x","contacts":[],"selected":"","recents":[]}"#.utf8)
        XCTAssertNil(try? JSONDecoder().decode(KeyboardLink.self, from: old))
    }

    func testKeyboardRewriteLetsServerPickCondition() {
        XCTAssertEqual(KeyboardClient.rewriteBody(contact: "c1", draft: "넵"),
                       ["contact_id": "c1", "draft_text": "넵", "condition": "auto"])
    }
}

final class DraftReplacementTests: XCTestCase {
    func testPlanDeletesWholeDraftFromItsEnd() {
        XCTAssertEqual(DraftReplacement.plan(requested: "넹 보낼게여", before: "넹 보낼게여", after: nil),
                       DraftReplacement(forward: 0, deletions: 6))
        XCTAssertEqual(DraftReplacement.plan(requested: "넹 보낼게여", before: "넹 ", after: "보낼게여"),
                       DraftReplacement(forward: 4, deletions: 6))
    }

    func testEmojiCountsOnceForDeletionAndTwiceForCursor() {
        XCTAssertEqual(DraftReplacement.plan(requested: "네😊", before: "네", after: "😊"),
                       DraftReplacement(forward: 2, deletions: 2))
    }

    func testChangedOrEmptyInputHasNoPlan() {
        XCTAssertNil(DraftReplacement.plan(requested: "넹", before: "넹!", after: nil))
        XCTAssertNil(DraftReplacement.plan(requested: "", before: nil, after: nil))
    }
}

final class ImportJobTests: XCTestCase {
    private func job(_ fields: String) throws -> ImportJob {
        let json = #"{"id":"j1","imported":3,"duplicates":0,"episodes":2,"graph_episodes":0,"graph_error":null,"# + fields + "}"
        return try JSONDecoder().decode(ImportJob.self, from: Data(json.utf8))
    }

    func testProcessingJobKeepsPollingEvenWhenGraphIsOff() throws {
        let processing = try job(#""status":"processing","graph_status":"skipped""#)
        XCTAssertTrue(processing.styleActive)
        XCTAssertTrue(processing.active)
    }

    func testFinishedJobStopsPolling() throws {
        for graph in ["completed", "failed", "limited", "skipped"] {
            let done = try job(#""status":"completed","graph_status":""# + graph + #"""#)
            XCTAssertFalse(done.active, graph)
        }
        XCTAssertTrue(try job(#""status":"completed","graph_status":"running""#).active)
    }

    func testStatusMayBeMissing() throws {
        let old = try job(#""graph_status":"pending""#)
        XCTAssertNil(old.status)
        XCTAssertFalse(old.styleActive)
        XCTAssertTrue(old.active)
    }

    func testIgnoredSpeakerRolesAreOptional() throws {
        // 예전 서버 응답에는 필드가 없고, 진행 확인(GET) 응답은 늘 빈 목록이다.
        XCTAssertEqual(try job(#""status":"completed","graph_status":"skipped""#).ignoredRoles, [])
        XCTAssertEqual(try job(#""status":"completed","graph_status":"skipped","ignored_speaker_roles":[]"#).ignoredRoles, [])
        XCTAssertEqual(try job(#""status":"completed","graph_status":"skipped","ignored_speaker_roles":null"#).ignoredRoles, [])
    }

    func testIgnoredSpeakerRolesAreDecoded() throws {
        let fields = #""status":"completed","graph_status":"skipped","ignored_speaker_roles":"#
            + #"[{"name":"김민수","requested_role":"contact","stored_role":"me","messages":1},"#
            + #"{"name":"박지현","requested_role":"skip","stored_role":"contact","messages":2}]"#
        XCTAssertEqual(try job(fields).ignoredRoles, [
            IgnoredSpeakerRole(name: "김민수", requested_role: "contact", stored_role: "me", messages: 1),
            IgnoredSpeakerRole(name: "박지현", requested_role: "skip", stored_role: "contact", messages: 2),
        ])
    }
}

final class IgnoredRolesNoteTests: XCTestCase {
    private func role(_ name: String, _ requested: String = "contact", _ stored: String = "me",
                      _ messages: Int = 3) -> IgnoredSpeakerRole {
        IgnoredSpeakerRole(name: name, requested_role: requested, stored_role: stored, messages: messages)
    }

    func testNoIgnoredRolesMeansNoNote() {
        XCTAssertNil(IgnoredRolesNote.make(imported: 5, ignored: []))
        XCTAssertNil(IgnoredRolesNote.make(imported: 0, ignored: []))
    }

    func testOneRoleIsOneParagraph() {
        let note = IgnoredRolesNote.make(imported: 4, ignored: [role("김민수", "contact", "me", 1234)])
        XCTAssertEqual(note?.head, "이미 가져온 메시지의 화자는 바뀌지 않았어요: 김민수('상대'로 골랐지만 '나'로 저장된 메시지 1,234개). "
            + "바꾸거나 빼려면 PC 웹에서 상대 화면의 과거 대화에 있는 '화자별로 고치기'를 써 주세요.")
        XCTAssertEqual(note?.items, [])
        XCTAssertNil(note?.more)
        XCTAssertNil(note?.tail)
        XCTAssertEqual(note?.text, note?.head)
    }

    func testSeveralRolesBecomeAList() {
        let note = IgnoredRolesNote.make(imported: 4, ignored: [role("김민수"), role("박지현", "skip", "contact", 2)])
        XCTAssertEqual(note?.head, "이미 가져온 메시지의 화자는 바뀌지 않았어요.")
        XCTAssertEqual(note?.items, [
            IgnoredRolesNote.Item(name: "김민수", detail: "'상대'로 골랐지만 '나'로 저장된 메시지 3개"),
            IgnoredRolesNote.Item(name: "박지현", detail: "'제외'로 골랐지만 '상대'로 저장된 메시지 2개"),
        ])
        XCTAssertNil(note?.more)
        XCTAssertEqual(note?.tail, IgnoredRolesNote.how)
        XCTAssertEqual(note?.text, "이미 가져온 메시지의 화자는 바뀌지 않았어요. 김민수('상대'로 골랐지만 '나'로 저장된 메시지 3개), "
            + "박지현('제외'로 골랐지만 '상대'로 저장된 메시지 2개). " + IgnoredRolesNote.how)
    }

    func testMoreThanFiveNamesAreCounted() {
        let note = IgnoredRolesNote.make(imported: 1, ignored: (1...7).map { role("화자\($0)") })
        XCTAssertEqual(note?.items.count, 5)
        XCTAssertEqual(note?.items.last?.name, "화자5")
        XCTAssertEqual(note?.more, "외 2건")
        XCTAssertTrue(note?.text.contains("화자5('상대'로 골랐지만 '나'로 저장된 메시지 3개) 외 2건. ") ?? false)
    }

    func testNothingNewExplainsSkipAndDoesNotSuggestDeleting() {
        let one = IgnoredRolesNote.make(imported: 0, ignored: [role("김민수")])
        XCTAssertTrue(one?.head.hasPrefix("이미 가져온 대화와 같은 내용이라 건너뛰었어요.") ?? false)
        XCTAssertTrue(one?.head.hasSuffix("'화자별로 고치기'를 써 주세요. 대화방을 지우지 않아도 돼요.") ?? false)

        let many = IgnoredRolesNote.make(imported: 0, ignored: [role("김민수"), role("박지현")])
        XCTAssertEqual(many?.head, IgnoredRolesNote.skippedKept + ".")
        XCTAssertEqual(many?.tail, IgnoredRolesNote.how + IgnoredRolesNote.noDelete)
    }

    func testMalformedEntriesAreLeftOut() {
        let broken = [
            IgnoredSpeakerRole(name: nil, requested_role: "me", stored_role: "contact", messages: 1),
            IgnoredSpeakerRole(name: "", requested_role: "me", stored_role: "contact", messages: 1),
            IgnoredSpeakerRole(name: "가", requested_role: "boss", stored_role: "contact", messages: 1),
            IgnoredSpeakerRole(name: "나", requested_role: "me", stored_role: nil, messages: 1),
        ]
        XCTAssertNil(IgnoredRolesNote.make(imported: 2, ignored: broken))
        let note = IgnoredRolesNote.make(imported: 2, ignored: broken + [role("김민수", "me", "contact", 0)])
        XCTAssertEqual(note?.items, [])
        XCTAssertTrue(note?.head.contains("김민수('나'로 골랐지만 '상대'로 저장된 메시지 0개)") ?? false)
    }
}

/// 앱 그룹 파일 왕복. 테스트 호스트가 앱이라 `Bundle.main`의 `PersonaAppGroup`으로 컨테이너가 열린다.
/// 파일은 테스트끼리 공유하므로 매번 지워 순서 의존을 없앤다.
final class AppGroupFileTests: XCTestCase {
    private let linkFile = "keyboard-link.json"

    override func setUpWithError() throws {
        try XCTSkipIf(containerURL() == nil, "앱 그룹 컨테이너를 열 수 없다(서명·entitlements 확인)")
        wipe()
    }

    override func tearDown() { wipe() }

    private func containerURL() -> URL? {
        guard let group = Bundle.main.object(forInfoDictionaryKey: "PersonaAppGroup") as? String else { return nil }
        return FileManager.default.containerURL(forSecurityApplicationGroupIdentifier: group)
    }

    private func wipe() {
        try? KeyboardMessage.clear()
        KeyboardLink.clear()
    }

    private func link() -> KeyboardLink {
        KeyboardLink(server: "https://example.test", token: "tok-1",
                     contacts: [.init(id: "a", alias: "팀장님", ready: true), .init(id: "b", alias: "친구", ready: false)],
                     selected: "a", recents: ["a"])
    }

    func testAppGroupContainerOpensInTestHost() {
        XCTAssertNotNil(containerURL())
        XCTAssertNoThrow(try SharedContainer.file("probe.txt"))
    }

    func testMessageRoundTripsAndClears() throws {
        XCTAssertNil(KeyboardMessage.read())
        try KeyboardMessage.save("넵 확인했습니다.")
        XCTAssertEqual(KeyboardMessage.read(), "넵 확인했습니다.")
        try KeyboardMessage.clear()
        XCTAssertNil(KeyboardMessage.read())
        XCTAssertNoThrow(try KeyboardMessage.clear(), "없는 파일을 지워도 오류가 아니다")
    }

    func testMessageOverwriteReplacesPreviousText() throws {
        try KeyboardMessage.save("첫 번째 글")
        try KeyboardMessage.save("둘째")
        XCTAssertEqual(KeyboardMessage.read(), "둘째")
    }

    func testMessageKeepsEmptyEmojiNewlinesAndLongText() throws {
        try KeyboardMessage.save("")
        XCTAssertEqual(KeyboardMessage.read(), "")
        for text in ["네😊👨‍👩‍👧 감사합니다", "첫 줄\n\n셋째 줄\r\n끝", String(repeating: "가나다 라마바\n", count: 5000)] {
            try KeyboardMessage.save(text)
            XCTAssertEqual(KeyboardMessage.read(), text)
        }
    }

    func testLinkRoundTripsThroughFile() throws {
        XCTAssertNil(KeyboardLink.load())
        var value = link()
        value.choose("b")
        try value.save()
        XCTAssertEqual(KeyboardLink.load(), value)
        XCTAssertEqual(KeyboardLink.load()?.recents, ["b", "a"])
        XCTAssertEqual(KeyboardLink.load()?.selected, "b")
    }

    func testLinkSaveOverwritesAndClearRemoves() throws {
        try link().save()
        var changed = link()
        changed.token = "tok-2"
        try changed.save()
        XCTAssertEqual(KeyboardLink.load()?.token, "tok-2")
        KeyboardLink.clear()
        XCTAssertNil(KeyboardLink.load())
        KeyboardLink.clear() // 없는 파일을 또 지워도 죽지 않는다
    }

    func testCorruptedOrOldLinkFileLoadsAsNil() throws {
        let url = try SharedContainer.file(linkFile)
        try Data("{ 깨진 json".utf8).write(to: url)
        XCTAssertNil(KeyboardLink.load())
        try Data().write(to: url)
        XCTAssertNil(KeyboardLink.load())
        try Data(#"{"server":"https://example.test","cookie":"c","csrf":"x","contacts":[],"selected":"","recents":[]}"#.utf8).write(to: url)
        XCTAssertNil(KeyboardLink.load(), "쿠키 시절 파일은 읽지 않는다")
        try link().save()
        XCTAssertEqual(KeyboardLink.load(), link(), "깨진 파일 위에 새로 써도 된다")
    }

    func testMessageAndLinkFilesDoNotInterfere() throws {
        try link().save()
        try KeyboardMessage.save("글")
        try KeyboardMessage.clear()
        XCTAssertEqual(KeyboardLink.load(), link())
        KeyboardLink.clear()
        try KeyboardMessage.save("글")
        XCTAssertEqual(KeyboardMessage.read(), "글")
    }
}
