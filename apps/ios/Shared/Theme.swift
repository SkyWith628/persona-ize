import SwiftUI
import UIKit

/// 앱과 키보드가 함께 쓰는 디자인 토큰. 색 값은 웹(`backend/app/web/css/tokens.css`)과 같다.
/// 화면 코드에는 색·간격 숫자를 직접 적지 않고 여기 이름만 쓴다.
///
/// 의미 색: accent = 주 행동(하나), ok = 지킨 사실, warn = 확인할 것·원문 유지, bad = 삭제·오류.
/// 글자는 시스템 글자 스타일(.largeTitle, .body …)을 써서 사용자의 글자 크기 설정을 따른다.
///
/// 12/18 다듬기: 금융 앱(토스)의 결을 참고했다 — 차가운 회색 바탕 위 흰 면, 진한 남색 글자, 선명한 파랑 하나,
/// 더 둥근 모서리(20pt), 아주 옅은 그림자, 누르면 0.97배로 줄었다 튕기듯 돌아오는 버튼. 로고·이름·그림은 쓰지 않는다.
enum Theme {
    /// 밝은·어두운 모드에 따라 바뀌는 색 (UIKit용 — 키보드 확장이 쓴다).
    enum Palette {
        static let bg = dynamic(0xF2F4F6, 0x101013)
        static let surface = dynamic(0xFFFFFF, 0x1C1C21)
        static let surface2 = dynamic(0xF2F4F6, 0x2A2A31)
        static let ink = dynamic(0x191F28, 0xF2F3F5)
        static let ink2 = dynamic(0x333D4B, 0xD6D9DE)
        static let muted = dynamic(0x606B78, 0x9EA5AF)
        static let line = dynamic(0xE5E8EB, 0x2C2C34)
        /// 흰 글자를 올리는 면이라 어두운 모드도 같은 파랑(대비 4.8).
        static let accent = dynamic(0x1F6CE6, 0x1F6CE6)
        /// 옅은 파랑 면·어두운 바탕 위의 파란 글자.
        static let accentStrong = dynamic(0x1B64DA, 0x7CB0FF)
        static let accentInk = dynamic(0xFFFFFF, 0xFFFFFF)
        static let accentSoft = dynamic(0xE8F3FF, 0x1B2A44)
        static let ok = dynamic(0x04794B, 0x3FD08A)
        static let okSoft = dynamic(0xE6F6EF, 0x133026)
        static let warn = dynamic(0x8A5300, 0xF2BD5B)
        static let warnSoft = dynamic(0xFFF6DC, 0x3D3110)
        static let bad = dynamic(0xC81E2B, 0xFF7A84)
        static let badSoft = dynamic(0xFFEEEE, 0x3A1C20)

        static func dynamic(_ light: UInt32, _ dark: UInt32) -> UIColor {
            UIColor { $0.userInterfaceStyle == .dark ? rgb(dark) : rgb(light) }
        }

        private static func rgb(_ hex: UInt32) -> UIColor {
            UIColor(red: CGFloat((hex >> 16) & 0xFF) / 255, green: CGFloat((hex >> 8) & 0xFF) / 255,
                    blue: CGFloat(hex & 0xFF) / 255, alpha: 1)
        }
    }

    // SwiftUI용 색
    static let bg = Color(uiColor: Palette.bg)
    static let surface = Color(uiColor: Palette.surface)
    static let surface2 = Color(uiColor: Palette.surface2)
    static let ink = Color(uiColor: Palette.ink)
    static let ink2 = Color(uiColor: Palette.ink2)
    static let muted = Color(uiColor: Palette.muted)
    static let line = Color(uiColor: Palette.line)
    static let accent = Color(uiColor: Palette.accent)
    static let accentStrong = Color(uiColor: Palette.accentStrong)
    static let accentInk = Color(uiColor: Palette.accentInk)
    static let accentSoft = Color(uiColor: Palette.accentSoft)
    static let ok = Color(uiColor: Palette.ok)
    static let okSoft = Color(uiColor: Palette.okSoft)
    static let warn = Color(uiColor: Palette.warn)
    static let warnSoft = Color(uiColor: Palette.warnSoft)
    static let bad = Color(uiColor: Palette.bad)
    static let badSoft = Color(uiColor: Palette.badSoft)

    /// 간격 (4의 배수).
    enum Space {
        static let xs: CGFloat = 4
        static let s: CGFloat = 8
        static let m: CGFloat = 12
        static let l: CGFloat = 16
        static let xl: CGFloat = 24
        static let xxl: CGFloat = 32
        static let xxxl: CGFloat = 48
    }

    /// 모서리.
    enum Radius {
        static let s: CGFloat = 8
        static let m: CGFloat = 14
        static let l: CGFloat = 20
    }

    /// 누르는 것의 반응: 0.97배로 줄었다가 살짝 튕기며 돌아온다.
    static let pressScale: CGFloat = 0.97
    static let pressSpring = Animation.spring(response: 0.28, dampingFraction: 0.68)
    /// 카드 그림자(밝은 모드에서만 보일 만큼 옅게).
    static let cardShadow = Color.black.opacity(0.05)

    /// 화면의 주 버튼 높이. 누를 수 있는 것은 44pt보다 작게 만들지 않는다 (HIG).
    static let controlHeight: CGFloat = 56
    static let minTouch: CGFloat = 44
}

// MARK: - 버튼

/// 화면의 주 행동 하나. 가로를 꽉 채우고 엄지가 닿는 아래쪽에 둔다.
struct PrimaryButtonStyle: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View { Face(configuration: configuration) }

    private struct Face: View {
        let configuration: Configuration
        @Environment(\.isEnabled) private var enabled

        var body: some View {
            configuration.label
                .font(.headline)
                .frame(maxWidth: .infinity, minHeight: Theme.controlHeight)
                .foregroundStyle(enabled ? Theme.accentInk : Theme.muted)
                .background(enabled ? Theme.accent : Theme.surface2,
                            in: RoundedRectangle(cornerRadius: Theme.Radius.m, style: .continuous))
                .brightness(configuration.isPressed ? -0.06 : 0)
                .scaleEffect(configuration.isPressed ? Theme.pressScale : 1)
                .animation(Theme.pressSpring, value: configuration.isPressed)
                .contentShape(Rectangle())
        }
    }
}

/// 보조 행동. 옅은 파랑 면(accentSoft) 위의 강조색 글자.
struct SecondaryButtonStyle: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View { Face(configuration: configuration) }

    private struct Face: View {
        let configuration: Configuration
        @Environment(\.isEnabled) private var enabled

        var body: some View {
            configuration.label
                .font(.subheadline.weight(.semibold))
                .frame(maxWidth: .infinity, minHeight: Theme.minTouch)
                .foregroundStyle(enabled ? Theme.accentStrong : Theme.muted)
                .background(enabled ? Theme.accentSoft : Theme.surface2,
                            in: RoundedRectangle(cornerRadius: Theme.Radius.m, style: .continuous))
                .opacity(configuration.isPressed ? 0.8 : 1)
                .scaleEffect(configuration.isPressed ? Theme.pressScale : 1)
                .animation(Theme.pressSpring, value: configuration.isPressed)
                .contentShape(Rectangle())
        }
    }
}

extension ButtonStyle where Self == PrimaryButtonStyle {
    static var primary: PrimaryButtonStyle { PrimaryButtonStyle() }
}

extension ButtonStyle where Self == SecondaryButtonStyle {
    static var secondary: SecondaryButtonStyle { SecondaryButtonStyle() }
}

// MARK: - 면·꼬리표

extension View {
    /// 카드: 테두리 없이 면(surface)·넉넉한 안쪽 여백·아주 옅은 그림자로 구분한다.
    func card(padding: CGFloat = Theme.Space.l, fill: Color = Theme.surface) -> some View {
        self.padding(padding)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(fill, in: RoundedRectangle(cornerRadius: Theme.Radius.l, style: .continuous))
            .shadow(color: Theme.cardShadow, radius: 10, x: 0, y: 2)
    }

    /// 화면에 들어올 때 아래에서 살짝 떠오르며 나타난다(감속). 움직임 줄이기 설정이면 바로 보인다.
    func riseIn(delay: Double = 0) -> some View { modifier(RiseIn(delay: delay)) }

    /// 화면 바탕색(bg). List·Form에 쓰면 시스템 회색 대신 앱 바탕이 깔린다.
    func screenBackground() -> some View {
        self.scrollContentBackground(.hidden).background(Theme.bg.ignoresSafeArea())
    }
}

/// 상태 꼬리표. 색만이 아니라 기호(SF Symbol)와 문구를 함께 쓴다.
struct Tag: View {
    enum Kind { case ok, warn, bad, neutral }

    let text: String
    var kind: Kind = .neutral
    var systemImage: String?

    private var colors: (ink: Color, fill: Color) {
        switch kind {
        case .ok: return (Theme.ok, Theme.okSoft)
        case .warn: return (Theme.warn, Theme.warnSoft)
        case .bad: return (Theme.bad, Theme.badSoft)
        case .neutral: return (Theme.ink2, Theme.surface2)
        }
    }

    var body: some View {
        HStack(spacing: Theme.Space.xs) {
            if let systemImage { Image(systemName: systemImage) }
            Text(text)
        }
        .font(.caption.weight(.medium))
        .foregroundStyle(colors.ink)
        .padding(.horizontal, Theme.Space.s).padding(.vertical, Theme.Space.xs)
        .background(colors.fill, in: RoundedRectangle(cornerRadius: Theme.Radius.s, style: .continuous))
    }
}

// MARK: - 머리글자 동그라미

/// 목록 줄 앞의 동그란 머리글자(이름의 첫 글자). 관계마다 옅은 면 + 진한 글자. 낭독기는 이름을 이미 읽으므로 숨긴다.
struct Avatar: View {
    let name: String
    var relationship: String?
    var size: CGFloat = 40

    private var colors: (ink: Color, fill: Color) {
        switch relationship {
        case "superior": return (Theme.accentStrong, Theme.accentSoft)
        case "colleague", "subordinate": return (Theme.ok, Theme.okSoft)
        case "friend", "family", "partner": return (Theme.warn, Theme.warnSoft)
        default: return (Theme.ink2, Theme.surface2)
        }
    }

    private var initial: String {
        let trimmed = name.trimmingCharacters(in: .whitespaces)
        return trimmed.first.map { String($0).uppercased() } ?? "?"
    }

    var body: some View {
        let palette = colors
        return Text(initial)
            .font(.headline)
            .foregroundStyle(palette.ink)
            .frame(width: size, height: size)
            .background(palette.fill, in: Circle())
            .accessibilityHidden(true)
    }
}

/// `riseIn()`의 몸체.
private struct RiseIn: ViewModifier {
    let delay: Double
    @State private var shown = false
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    func body(content: Content) -> some View {
        content
            .opacity(shown || reduceMotion ? 1 : 0)
            .offset(y: shown || reduceMotion ? 0 : 10)
            .onAppear {
                guard !shown else { return }
                withAnimation(.timingCurve(0.22, 1, 0.36, 1, duration: 0.32).delay(delay)) { shown = true }
            }
    }
}
