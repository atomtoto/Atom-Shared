import SwiftUI
#if os(iOS)
import UIKit
#elseif os(macOS)
import AppKit
#endif

/// A link shown as a cover card: artwork fills the row, the page title and
/// address sit on a scrim, tapping the card opens the URL, and a long press
/// offers to copy or share it.
public struct LinkPreview: View {
    @Environment(\.locale) private var locale

    private let destination: URL
    private let title: String

    public init(destination: URL, title: String) {
        self.destination = destination
        self.title = title
    }

    public var body: some View {
        Link(destination: destination) {
            Color.clear
                .aspectRatio(16 / 9, contentMode: .fit)
                .overlay {
                    Image("PortfolioCover", bundle: .module)
                        .resizable()
                        .scaledToFill()
                        .accessibilityHidden(true)
                }
                .overlay {
                    LinearGradient(
                        stops: [
                            .init(color: .black.opacity(0), location: 0),
                            .init(color: .black.opacity(0.12), location: 0.5),
                            .init(color: .black.opacity(0.72), location: 1)
                        ],
                        startPoint: .top,
                        endPoint: .bottom
                    )
                }
                .overlay(alignment: .bottom) {
                    HStack(alignment: .bottom, spacing: 12) {
                        VStack(alignment: .leading, spacing: 3) {
                            Text(title)
                                .font(.title3.weight(.semibold))
                            Text(address)
                                .font(.caption)
                                .opacity(0.85)
                        }
                        .lineLimit(1)
                        .minimumScaleFactor(0.8)
                        Spacer(minLength: 0)
                        Image(systemName: "arrow.up.forward")
                            .font(.footnote.weight(.bold))
                            .frame(width: 28, height: 28)
                            .background(.white.opacity(0.22), in: Circle())
                    }
                    .foregroundStyle(.white)
                    .padding(14)
                }
                .clipShape(cardShape)
                .overlay {
                    cardShape.strokeBorder(.white.opacity(0.14), lineWidth: 0.5)
                }
                .shadow(color: .black.opacity(0.18), radius: 8, y: 3)
        }
        .accessibilityLabel(title)
        .contextMenu {
            Button(action: copyLink) {
                Label(localized("Copy Link"), systemImage: "doc.on.doc")
            }
            ShareLink(item: destination)
        }
    }

    private var cardShape: RoundedRectangle {
        RoundedRectangle(cornerRadius: 12, style: .continuous)
    }

    private var address: String {
        (destination.host() ?? "") + destination.path()
    }

    private func copyLink() {
        #if os(iOS)
        UIPasteboard.general.url = destination
        #elseif os(macOS)
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(destination.absoluteString, forType: .string)
        #endif
    }

    private func localized(_ text: String.LocalizationValue) -> String {
        atomSharedString(text, locale: locale)
    }
}
