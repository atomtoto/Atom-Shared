import SwiftUI

/// The support page shared by Atom's apps, the same on iPhone, iPad and Mac:
/// a donation on Ko-fi in the apps that accept one, and ways to make the app
/// known. The strings come from this package, so the page follows the system
/// language (English or French).
public struct SupportView: View {
    @Environment(\.locale) private var locale

    private let app: AboutMeApp
    /// Where to donate; `nil` when the page offers no donation.
    let donationPage: URL?

    /// - Parameter acceptsDonations: Whether the page links to Ko-fi. Leave it
    ///   off in an app from the App Store, where App Review only accepts tips
    ///   made with In-App Purchase (guideline 3.1.1).
    public init(app: AboutMeApp, acceptsDonations: Bool = false) {
        self.app = app
        donationPage = acceptsDonations ? DonationLink.kofi : nil
    }

    public var body: some View {
        Form {
            Section {
                VStack(alignment: .leading, spacing: 8) {
                    Label {
                        Text(localized("Thanks for using \(app.name)!"))
                    } icon: {
                        Text("💛")
                    }
                        .font(.title2.weight(.semibold))
                        .foregroundStyle(.tint)
                    Text(localized("I'm a student and I make this app on my own. If you like it, here's how you can help."))
                }
                .padding(.vertical, 4)
            }

            if let donationPage {
                Section {
                    Link(destination: donationPage) {
                        Label(localized("Donate on Ko-fi"), systemImage: "cup.and.saucer")
                    }
                } footer: {
                    // Keep it a gift: a donation that unlocked something would be a sale.
                    Text(localized("Ko-fi opens in your browser, where you choose the amount. A donation is a gift: it unlocks nothing in the app."))
                }
            }

            Section {
                ShareLink(item: app.page) {
                    Label(localized("Share \(app.name)"), systemImage: "square.and.arrow.up")
                }
                if let repository = app.repository {
                    Link(destination: repository) {
                        Label(localized("Star it on GitHub"), systemImage: "star")
                    }
                }
            } header: {
                Text(localized("Spread the word"))
            } footer: {
                Text(localized("It's free, and it helps other people find the app."))
            }
        }
        .navigationTitle(localized("Support \(app.name)"))
        #if os(iOS)
        .navigationBarTitleDisplayMode(.inline)
        #endif
    }

    private func localized(_ text: String.LocalizationValue) -> String {
        atomSharedString(text, locale: locale)
    }
}
