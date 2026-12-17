import SwiftUI

enum StudyStyle {
    static let page = rgb(0xF2F2F7)
    static let card = Color.white
    static let ink = rgb(0x1C1C1E)
    static let secondary = rgb(0x8E8E93)
    static let separator = rgb(0xE5E5EA)
    static let fill = rgb(0xE9E9EB)
    static let blue = rgb(0x007AFF)
    static let orange = rgb(0xFF9500)
    static let red = rgb(0xFF3B30)
    static let green = rgb(0x34C759)

    private static func rgb(_ hex: Int) -> Color {
        Color(red: Double(hex >> 16) / 255, green: Double((hex >> 8) & 255) / 255,
              blue: Double(hex & 255) / 255)
    }

    static func courseColor(_ name: String) -> Color {
        let colors = [rgb(0x265EB6), rgb(0x8A35C9), rgb(0x007C73), rgb(0xBB2531), rgb(0x996007)]
        let index = name.utf8.reduce(0) { ($0 * 31 + Int($1)) % colors.count }
        return colors[index]
    }
}

extension View {
    func studyCard(padding: CGFloat = 16) -> some View {
        self.padding(padding)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background {
                RoundedRectangle(cornerRadius: 20, style: .continuous)
                    .fill(StudyStyle.card)
                    .shadow(color: .black.opacity(0.055), radius: 2, y: 1)
            }
    }
}

struct StudyPage<Content: View>: View {
    let title: String
    let content: Content

    init(_ title: String, @ViewBuilder content: () -> Content) {
        self.title = title
        self.content = content()
    }

    var body: some View {
        ScrollView {
            LazyVStack(alignment: .leading, spacing: 12) {
                content
            }
            .padding(.horizontal, 16)
            .padding(.vertical, 12)
        }
        .background(StudyStyle.page)
        .navigationTitle(title)
        .navigationBarTitleDisplayMode(.large)
        .toolbarBackground(StudyStyle.page, for: .navigationBar)
    }
}

struct StudySection<Content: View>: View {
    let title: String
    let content: Content

    init(_ title: String, @ViewBuilder content: () -> Content) {
        self.title = title
        self.content = content()
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(title)
                .font(.footnote.weight(.semibold))
                .foregroundStyle(StudyStyle.secondary)
                .padding(.leading, 6)
                .accessibilityAddTraits(.isHeader)
            VStack(alignment: .leading, spacing: 12) { content }
                .studyCard()
        }
    }
}

struct StudyButtonStyle: ButtonStyle {
    var primary = false
    @Environment(\.isEnabled) private var enabled

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.subheadline.weight(.semibold))
            .foregroundStyle(primary ? Color.white : StudyStyle.ink)
            .lineLimit(1)
            .minimumScaleFactor(0.85)
            .padding(.horizontal, 13)
            .frame(minHeight: 36)
            .background(primary ? StudyStyle.blue : StudyStyle.fill, in: RoundedRectangle(cornerRadius: 12))
            .opacity(!enabled ? 0.5 : configuration.isPressed ? 0.7 : 1)
    }
}

struct StudySegments<Option: Hashable>: View {
    let options: [Option]
    @Binding var selection: Option
    let label: (Option) -> String
    let count: (Option) -> Int

    var body: some View {
        HStack(spacing: 2) {
            ForEach(options, id: \.self) { option in
                let selected = selection == option
                Button {
                    selection = option
                } label: {
                    HStack(spacing: 4) {
                        Text(label(option))
                            .font(.subheadline.weight(selected ? .semibold : .regular))
                        Text(String(count(option)))
                            .font(.caption2.weight(.semibold).monospacedDigit())
                            .padding(.horizontal, 6)
                            .padding(.vertical, 2)
                            .foregroundStyle(selected ? Color.white : StudyStyle.secondary)
                            .background(selected ? StudyStyle.blue : StudyStyle.page, in: Capsule())
                    }
                    .foregroundStyle(StudyStyle.ink)
                    .lineLimit(1)
                    .minimumScaleFactor(0.75)
                    .frame(maxWidth: .infinity, minHeight: 36)
                    .background {
                        if selected {
                            Capsule().fill(.white).shadow(color: .black.opacity(0.1), radius: 2, y: 1)
                        }
                    }
                    .contentShape(Capsule())
                }
                .buttonStyle(.plain)
                .accessibilityAddTraits(selected ? .isSelected : [])
            }
        }
        .padding(4)
        .background(StudyStyle.separator, in: Capsule())
    }
}
