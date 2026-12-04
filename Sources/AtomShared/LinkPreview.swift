import SwiftUI
import LinkPresentation

/// A link shown with the site's own preview, the way rich links appear in
/// Messages: the title, address and image come from the page metadata.
public struct LinkPreview: View {
    @State private var metadata: LPLinkMetadata?

    private let destination: URL
    private let title: String

    public init(destination: URL, title: String) {
        self.destination = destination
        self.title = title
    }

    public var body: some View {
        LinkPreviewView(destination: destination, metadata: metadata)
            .frame(maxWidth: .infinity)
            .accessibilityLabel(title)
            .task(id: destination) {
                let provider = LPMetadataProvider()
                metadata = try? await provider.startFetchingMetadata(for: destination)
            }
    }
}

#if os(iOS)
private struct LinkPreviewView: UIViewRepresentable {
    let destination: URL
    let metadata: LPLinkMetadata?

    func makeUIView(context: Context) -> LPLinkView {
        let view = LPLinkView(url: destination)
        if let metadata { view.metadata = metadata }
        return view
    }

    func updateUIView(_ view: LPLinkView, context: Context) {
        if let metadata { view.metadata = metadata }
    }
}
#elseif os(macOS)
private struct LinkPreviewView: NSViewRepresentable {
    let destination: URL
    let metadata: LPLinkMetadata?

    func makeNSView(context: Context) -> LPLinkView {
        let view = LPLinkView(url: destination)
        if let metadata { view.metadata = metadata }
        return view
    }

    func updateNSView(_ view: LPLinkView, context: Context) {
        if let metadata { view.metadata = metadata }
    }
}
#endif
