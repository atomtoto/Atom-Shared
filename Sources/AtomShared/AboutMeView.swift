import SwiftUI

public enum AboutMeApp {
    case eval, betterYouTube, bmsPilot, refine, zePilot

    var name: String {
        switch self {
        case .eval: "Eval"
        case .betterYouTube: "Better YouTube"
        case .bmsPilot: "BMS Pilot"
        case .refine: "Refine"
        case .zePilot: "ZE Pilot"
        }
    }

    /// The app's GitHub repository; `nil` when it is private, as opening it
    /// only leads to a page not found.
    var repository: URL? {
        switch self {
        case .eval: URL(string: "https://github.com/atomtoto/Eval")
        case .betterYouTube: URL(string: "https://github.com/atomtoto/Better-YouTube")
        case .bmsPilot: nil
        case .refine: URL(string: "https://github.com/atomtoto/Refine")
        case .zePilot: URL(string: "https://github.com/atomtoto/ZE-Pilot")
        }
    }

    /// The page that presents the app to someone who doesn't have it.
    var page: URL {
        repository ?? URL(string: "https://atomtoto.github.io/BMS-Pilot/support.html")!
    }
}

public struct AboutMeView<Feedback: View>: View {
    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.locale) private var locale

    /// The size of the other apps' icons, scaled with the text like the app icon previews.
    @ScaledMetric(relativeTo: .body) private var appIconSize: CGFloat = 40

    private let app: AboutMeApp
    private let feedback: () -> Feedback

    public init(app: AboutMeApp, @ViewBuilder feedback: @escaping () -> Feedback) {
        self.app = app
        self.feedback = feedback
    }

    public var body: some View {
        Form {
            Section {
                VStack(alignment: .leading, spacing: 8) {
                    Label {
                        Text(localized("Hi, I'm Atom!"))
                    } icon: {
                        Text("🤟")
                    }
                        .font(.title2.weight(.semibold))
                        .foregroundStyle(.tint)
                    if app == .bmsPilot {
                        Text(localized("I'm an INSA Lyon student and the person behind \(app.name) and One BMS. One student, a few projects, and a lot of batteries to understand!"))
                    } else {
                        Text(localized("I'm an INSA Lyon student and the person behind \(app.name)."))
                    }
                }
                .padding(.vertical, 4)
                .listRowSeparator(.hidden)

                // Keep the night skyline in frame and centre the clouds on the ridge.
                Color.clear
                    .aspectRatio(3, contentMode: .fit)
                    .overlay(alignment: colorScheme == .dark ? .bottom : .center) {
                        Image("AboutMeLandscape", bundle: .module)
                            .resizable()
                            .scaledToFill()
                    }
                    .clipped()
                    #if os(macOS)
                    .clipShape(.rect(cornerRadius: 8, style: .continuous))
                    #endif
                    .listRowInsets(EdgeInsets())
                    .listRowSeparator(.hidden)
                    .accessibilityHidden(true)
            }

            Section(localized("Find me online")) {
                Link(destination: URL(string: "https://www.instagram.com/atom_2jong/")!) {
                    Label("Instagram · @atom_2jong", systemImage: "arrow.up.forward.circle")
                }
                Link(destination: URL(string: "https://x.com/atom_2jong")!) {
                    Label("Twitter · @atom_2jong", systemImage: "arrow.up.forward.circle")
                }
                Link(destination: URL(string: "https://github.com/atomtoto")!) {
                    Label {
                        Text("GitHub · atomtoto")
                    } icon: {
                        Image("GitHubLogo", bundle: .module)
                            .resizable()
                            .scaledToFit()
                            .frame(width: 18, height: 18)
                    }
                }
                LinkPreview(destination: PortfolioLink.destination(locale: locale), title: localized("Portfolio"))
                    .padding(.top, 4)
            }

            if app == .bmsPilot {
                Section(localized("One BMS")) {
                    Text(localized("Alongside this app, I'm designing One BMS: a modular battery management system. The idea is to let identical, independent modules work together as peers, from a DIY e-bike battery to larger packs."))
                    Text(localized("One BMS is still in development, with no hardware prototype yet. \(app.name) is its companion app; One BMS connectivity is still to come."))
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                    LabeledContent {
                        Text(localized("Coming soon"))
                    } label: {
                        Label(localized("One BMS website"), systemImage: "globe")
                    }
                    .foregroundStyle(.secondary)
                }
            }

            Section {
                if app != .betterYouTube {
                    otherApp(
                        "Better YouTube",
                        description: "An unofficial YouTube app with native playback controls and playlists.",
                        destination: AboutMeApp.betterYouTube.page,
                        icon: "BetterYouTubeAppIcon"
                    )
                }
                if app != .bmsPilot {
                    otherApp(
                        "BMS Pilot",
                        description: "Monitor cell voltages, temperatures, and battery status over Bluetooth.",
                        destination: AboutMeApp.bmsPilot.page,
                        icon: "BMSPilotAppIcon"
                    )
                }
                if app != .eval {
                    otherApp(
                        "Eval",
                        description: "A calculator for formulas, variables and units, with live results and equation solving.",
                        destination: AboutMeApp.eval.page,
                        icon: "EvalAppIcon"
                    )
                }
                if app != .refine {
                    otherApp(
                        "Refine",
                        description: "Analyse and enhance your music files on your iPhone, with before-and-after listening.",
                        destination: AboutMeApp.refine.page,
                        icon: "RefineAppIcon"
                    )
                }
                if app != .zePilot {
                    otherApp(
                        "ZE Pilot",
                        description: "See the battery, charge and fault codes of your Kangoo Z.E. through an OBD2 adapter.",
                        destination: AboutMeApp.zePilot.page,
                        icon: "ZEPilotAppIcon"
                    )
                }
            } header: {
                Text(localized("My other apps"))
            }

            Section {
                Text(localized("Thanks for giving \(app.name) a try. A bug report, an idea, or a few kind words are always welcome!"))
                NavigationLink(destination: feedback) {
                    Label(localized("Say hello or share an idea"), systemImage: "text.bubble")
                }
            }
        }
        .navigationTitle(localized("About Me"))
        #if os(iOS)
        .navigationBarTitleDisplayMode(.inline)
        #endif
    }

    @ViewBuilder
    private func otherApp(
        _ name: String,
        description: String.LocalizationValue,
        destination: URL? = nil,
        icon: String
    ) -> some View {
        let label = HStack(spacing: 12) {
            AppIconPreview(Image(icon, bundle: .module), size: appIconSize)
            VStack(alignment: .leading, spacing: 3) {
                Text(name)
                    .foregroundStyle(.primary)
                Text(localized(description))
                    .font(.footnote)
                    .foregroundStyle(.secondary)
            }
            .multilineTextAlignment(.leading)
            Spacer()
            if destination != nil {
                Image(systemName: "chevron.right")
                    .font(.footnote.weight(.semibold))
                    .foregroundStyle(.tertiary)
            }
        }
        .padding(.vertical, 2)
        if let destination {
            Link(destination: destination) { label }
                .foregroundStyle(.primary)
        } else {
            label
                .accessibilityElement(children: .combine)
        }
    }

    private func localized(_ text: String.LocalizationValue) -> String {
        atomSharedString(text, locale: locale)
    }
}
