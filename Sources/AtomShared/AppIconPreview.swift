import SwiftUI

/// Displays a flattened Icon Composer export, including its original corner shape.
public struct AppIconPreview: View {
    @Environment(\.colorScheme) private var colorScheme

    private let image: Image
    private let size: CGFloat

    public init(_ image: Image, size: CGFloat) {
        self.image = image
        self.size = size
    }

    public var body: some View {
        image
            .renderingMode(.original)
            .resizable()
            .scaledToFit()
            .frame(width: size, height: size)
            .shadow(color: colorScheme == .light ? .black.opacity(0.15) : .clear, radius: 1.25, y: 0.5)
            .accessibilityHidden(true)
    }
}
