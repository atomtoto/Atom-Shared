# AtomShared

AtomShared provides the SwiftUI About Me page, feedback form and support page. It includes English and French strings and the
About Me images. Each app supplies its own `FeedbackDestination` and applies
its own settings-page styling.

The support page offers a donation only in apps that set
`acceptsDonations: true`. Leave it off on the App Store, which only accepts tips
made with In-App Purchase. The Ko-fi address is in `DonationLink.swift`.

Add `https://github.com/atomtoto/Atom-Shared.git` as a Swift package and link the
`AtomShared` product. Run `swift test` on macOS to test the form without sending
real feedback.
