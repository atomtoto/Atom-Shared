import SwiftUI

/// The feedback form shared by Atom's apps, the same on iPhone, iPad and Mac:
/// a message and an optional reply address sent to Formspree, with a GitHub
/// issue and an email as other ways to send the same message. Each app passes
/// its own `FeedbackDestination`; the strings come from this package, so the
/// form follows the system language (English or French).
public struct FeedbackView: View {
    @Environment(\.openURL) private var openURL
    @Environment(\.locale) private var locale
    @State private var model: FeedbackModel
    @State private var showingLinkError = false
    private let destination: FeedbackDestination

    public init(destination: FeedbackDestination) {
        self.destination = destination
        _model = State(wrappedValue: FeedbackModel(endpoint: destination.formspreeEndpoint))
    }

    public var body: some View {
        Form {
            Section {
                TextField(localized("Your feedback"), text: $model.message, axis: .vertical)
                    .lineLimit(5...10)
                    .accessibilityLabel(localized("Feedback message"))
                emailField
            } header: {
                Text(localized("Feedback"))
            } footer: {
                Text(localized("Your message and optional email address are sent to Formspree. Include an email address if you would like a reply."))
            }
            .disabled(model.isSending)

            Section {
                Button {
                    Task { await model.send() }
                } label: {
                    if model.isSending {
                        ProgressView(localized("Sending…"))
                    } else {
                        Label(localized("Send"), systemImage: "paperplane")
                    }
                }
                .disabled(!model.canSend)

                if !model.isConfigured {
                    Text(localized("Feedback sending is not configured yet."))
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                }

                switch model.submissionState {
                case .idle:
                    EmptyView()
                case .success:
                    Label(localized("Your feedback was accepted. Thank you!"), systemImage: "checkmark.circle")
                case .failure:
                    Label(localized("Could not send your feedback. Please try again."), systemImage: "exclamationmark.circle")
                }
            }

            Section {
                // Opening an issue on a private repository only leads to a page not found.
                if destination.githubRepositoryIsPublic {
                    Button {
                        open(FeedbackLinks.githubIssue(repository: destination.githubRepository, message: model.message))
                    } label: {
                        Label(localized("Open a GitHub Issue"), systemImage: "arrow.up.right.square")
                    }
                    .disabled(githubIssueURL == nil || model.isSending)

                    if githubIssueURL == nil {
                        Text(localized("Could not prepare the GitHub link for this message."))
                            .font(.footnote)
                            .foregroundStyle(.secondary)
                    }
                }

                Button {
                    if let address = destination.supportEmail {
                        open(FeedbackLinks.email(message: model.message, address: address, subject: destination.emailSubject))
                    }
                } label: {
                    Label(localized("Send an Email"), systemImage: "envelope")
                }
                .disabled(emailURL == nil || model.isSending)

                if emailURL == nil {
                    Text(destination.supportEmail == nil
                         ? localized("The contact email is not configured yet.")
                         : localized("Could not prepare the email link for this message."))
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                }
            } header: {
                Text(localized("Other ways to send feedback"))
            } footer: {
                if destination.githubRepositoryIsPublic {
                    Text(localized("You can also open an issue on the app's public GitHub repository."))
                }
            }
        }
        .navigationTitle(localized("Feedback"))
        #if os(iOS)
        .navigationBarTitleDisplayMode(.inline)
        .navigationBarBackButtonHidden(model.isSending)
        #endif
        .alert(localized("Unable to Open Link"), isPresented: $showingLinkError) {
            Button("OK", role: .cancel) { }
        } message: {
            Text(localized("Check that an app is available to open this link and try again."))
        }
    }

    private var githubIssueURL: URL? {
        FeedbackLinks.githubIssue(repository: destination.githubRepository, message: model.message)
    }

    private var emailURL: URL? {
        guard let address = destination.supportEmail else { return nil }
        return FeedbackLinks.email(message: model.message, address: address, subject: destination.emailSubject)
    }

    @ViewBuilder
    private var emailField: some View {
        #if os(iOS)
        TextField(localized("Email address (optional)"), text: $model.email)
            .keyboardType(.emailAddress)
            .textInputAutocapitalization(.never)
            .autocorrectionDisabled()
        #else
        TextField(localized("Email address (optional)"), text: $model.email)
            .autocorrectionDisabled()
        #endif
    }

    private func open(_ url: URL?) {
        guard let url else { return }
        openURL(url) { accepted in
            if !accepted { showingLinkError = true }
        }
    }

    private func localized(_ text: String.LocalizationValue) -> String {
        atomSharedString(text, locale: locale)
    }
}
