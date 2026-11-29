import Foundation

func atomSharedString(_ text: String.LocalizationValue, locale: Locale) -> String {
    String(localized: LocalizedStringResource(text, locale: locale, bundle: .atURL(Bundle.module.bundleURL)))
}
