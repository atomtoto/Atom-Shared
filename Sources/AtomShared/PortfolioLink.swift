import Foundation

/// The portfolio page, in the language of the app showing About Me.
enum PortfolioLink {
    static let french = URL(string: "https://atom.craft.me/portfolio-cv")!
    static let english = URL(string: "https://atom.craft.me/portfolio-cv/en")!

    static func destination(locale: Locale) -> URL {
        locale.language.languageCode?.identifier == "fr" ? french : english
    }
}
