import Foundation
import Testing
@testable import AtomShared

@Test("The portfolio link follows the language of the app")
func portfolioDestination() {
    #expect(PortfolioLink.french.absoluteString == "https://atom.craft.me/portfolio-cv")
    #expect(PortfolioLink.english.absoluteString == "https://atom.craft.me/portfolio-cv/en")

    for identifier in ["fr", "fr_FR", "fr_CA"] {
        #expect(PortfolioLink.destination(locale: Locale(identifier: identifier)) == PortfolioLink.french)
    }
    for identifier in ["en", "en_US", "en_GB", "de_DE", "es_ES"] {
        #expect(PortfolioLink.destination(locale: Locale(identifier: identifier)) == PortfolioLink.english)
    }
}
