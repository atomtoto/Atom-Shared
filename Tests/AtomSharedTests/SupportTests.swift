import Foundation
import Testing
@testable import AtomShared

@Suite("Support")
@MainActor
struct SupportTests {
    @Test("Only an app that accepts donations links to Ko-fi")
    func donations() {
        #expect(SupportView(app: .refine).donationPage == nil)
        #expect(SupportView(app: .betterYouTube, acceptsDonations: true).donationPage == DonationLink.kofi)
    }

    @Test("The donation link is a Ko-fi page")
    func donationLink() {
        guard let page = DonationLink.kofi else { return }
        #expect(page.scheme == "https")
        #expect(page.host() == "ko-fi.com")
        #expect(page.pathComponents.count == 2)
    }

    @Test("Only a public repository is offered, and every app has a page to share")
    func pages() {
        #expect(AboutMeApp.refine.repository == AboutMeApp.refine.page)
        #expect(AboutMeApp.bmsPilot.repository == nil)
        #expect(AboutMeApp.bmsPilot.page.host() == "atomtoto.github.io")
    }

    @Test("The page is translated, with the name of the app")
    func localization() {
        let french = Locale(identifier: "fr_FR")
        let app = "Refine"
        #expect(atomSharedString("Support \(app)", locale: french) == "Soutenir Refine")
        #expect(atomSharedString("Thanks for using \(app)!", locale: french) == "Merci d'utiliser Refine !")
        #expect(atomSharedString("Share \(app)", locale: french) == "Partager Refine")
        #expect(atomSharedString("Donate on Ko-fi", locale: french) == "Faire un don sur Ko-fi")
    }
}
