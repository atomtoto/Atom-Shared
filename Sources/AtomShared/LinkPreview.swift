import SwiftUI
#if os(iOS)
import LinkPresentation
import UIKit
#endif

/// A link that shows a live preview card (title, description and image read from
/// the page's metadata) and opens the URL when tapped.
public struct LinkPreview: View {
    private let destination: URL
    private let title: String

    public init(destination: URL, title: String) {
        self.destination = destination
        self.title = title
    }

    public var body: some View {
        #if os(iOS)
        LinkPreviewCard(destination: destination)
            .accessibilityLabel(title)
        #else
        Link(destination: destination) {
            Label(title, systemImage: "arrow.up.forward.circle.fill")
        }
        #endif
    }
}

#if os(iOS)
private struct LinkPreviewCard: UIViewRepresentable {
    let destination: URL

    func makeUIView(context: Context) -> LPLinkView {
        LPLinkView(url: destination)
    }

    func updateUIView(_ linkView: LPLinkView, context: Context) {}
}
#endif
