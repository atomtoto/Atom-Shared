import SwiftUI

/// Displays a flattened Icon Composer export, including its original corner shape.
public struct AppIconPreview: View {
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
            .accessibilityHidden(true)
    }
}
