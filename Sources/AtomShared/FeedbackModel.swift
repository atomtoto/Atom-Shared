import Foundation
import Observation

/// What one app fills in for its feedback form: its own Formspree endpoint,
/// contact address, GitHub repository and mail subject. The view and the model
/// take a destination, so each app only sets these values once.
public struct FeedbackDestination: Sendable {
    /// The Formspree endpoint of this app, e.g. `https://formspree.io/f/xxxx`.
    /// `nil` until the form exists: the Send button then stays disabled.
    public let formspreeEndpoint: URL?
    /// The address replies go to when the reader sends an email instead.
    public let supportEmail: String?
    /// The GitHub repository issues are opened on, e.g. `"atomtoto/Eval"`.
    public let githubRepository: String
    /// The subject of the fallback email, e.g. `"Eval feedback"`.
    public let emailSubject: String
    /// Whether the GitHub repository is public. A private one needs access to
    /// open an issue, and the footer says so.
    public let githubRepositoryIsPublic: Bool

    public init(
        formspreeEndpoint: URL? = nil,
        supportEmail: String? = nil,
        githubRepository: String = "",
        emailSubject: String = "Feedback",
        githubRepositoryIsPublic: Bool = true
    ) {
        self.formspreeEndpoint = formspreeEndpoint
        self.supportEmail = supportEmail
        self.githubRepository = githubRepository
        self.emailSubject = emailSubject
        self.githubRepositoryIsPublic = githubRepositoryIsPublic
    }
}

enum FeedbackLinks {
    /// A `issues/new` link on the given repository, with the message as the body.
    static func githubIssue(repository: String, message: String) -> URL? {
        let repository = repository.trimmingCharacters(in: .whitespacesAndNewlines)
        let parts = repository.split(separator: "/", omittingEmptySubsequences: false)
        let allowed = CharacterSet(charactersIn: "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_.")
        guard parts.count == 2,
              parts.allSatisfy({ !$0.isEmpty && $0 != "." && $0 != ".." && $0.unicodeScalars.allSatisfy(allowed.contains) }) else {
            return nil
        }
        var components = URLComponents()
        components.scheme = "https"
        components.host = "github.com"
        components.path = "/\(repository)/issues/new"
        components.percentEncodedQuery = query([("title", "Feedback"), ("body", message)])
        return components.url
    }

    /// A `mailto:` link to the given address with the message as the body.
    static func email(message: String, address: String, subject: String) -> URL? {
        let address = address.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !address.isEmpty, !address.contains(where: { $0.isWhitespace || $0.isNewline }),
              address.filter({ $0 == "@" }).count == 1,
              !address.hasPrefix("@"), !address.hasSuffix("@") else { return nil }
        var components = URLComponents()
        components.scheme = "mailto"
        components.path = address
        components.percentEncodedQuery = query([("subject", subject), ("body", message)])
        return components.url
    }

    private static func query(_ items: [(String, String)]) -> String? {
        // Encode '+' as well as '&' and '=' so mail clients and GitHub do not
        // reinterpret user input as spaces or additional query parameters.
        let allowed = CharacterSet(charactersIn: "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")
        let parts = items.compactMap { name, value -> String? in
            guard let encoded = value.addingPercentEncoding(withAllowedCharacters: allowed) else { return nil }
            return "\(name)=\(encoded)"
        }
        return parts.count == items.count ? parts.joined(separator: "&") : nil
    }
}

/// The state of the feedback form: the message, the optional reply address,
/// and the Formspree submission.
@MainActor
@Observable
final class FeedbackModel {
    enum SubmissionState: Equatable, Sendable {
        case idle, success, failure
    }

    var message = ""
    var email = ""
    private(set) var isSending = false
    private(set) var submissionState: SubmissionState = .idle

    private let endpoint: URL?
    private let session: URLSession

    init(endpoint: URL? = nil, session: URLSession = .shared) {
        self.endpoint = endpoint
        self.session = session
    }

    var isConfigured: Bool {
        guard let endpoint, let components = URLComponents(url: endpoint, resolvingAgainstBaseURL: false) else { return false }
        return components.scheme?.lowercased() == "https"
            && components.host?.lowercased() == "formspree.io"
            && components.path.hasPrefix("/f/") && components.path.count > 3
            && components.user == nil && components.password == nil
    }

    var canSend: Bool {
        isConfigured && !isSending && !message.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    }

    func send() async {
        guard canSend, let endpoint else { return }
        isSending = true
        submissionState = .idle
        defer { isSending = false }

        let sentMessage = message
        let replyAddress = email.trimmingCharacters(in: .whitespacesAndNewlines)
        var fields = ["message": sentMessage]
        if !replyAddress.isEmpty { fields["email"] = replyAddress }

        do {
            var request = URLRequest(url: endpoint)
            request.httpMethod = "POST"
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
            request.setValue("application/json", forHTTPHeaderField: "Accept")
            request.httpBody = try JSONEncoder().encode(fields)
            let (_, response) = try await session.data(for: request)
            guard let response = response as? HTTPURLResponse, (200..<300).contains(response.statusCode) else {
                submissionState = .failure
                return
            }
            if message == sentMessage { message = "" }
            submissionState = .success
        } catch {
            submissionState = .failure
        }
    }
}
