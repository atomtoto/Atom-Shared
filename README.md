# AtomShared

AtomShared provides the SwiftUI About Me page, feedback form and support page. It
includes English and French strings and the About Me images. Each app supplies
its own `FeedbackDestination` and applies its own settings-page styling.

The support page offers a donation only in apps that set
`acceptsDonations: true`. Leave it off on the App Store, which only accepts tips
made with In-App Purchase. The Ko-fi address is in `DonationLink.swift`.

Add `https://github.com/atomtoto/Atom-Shared.git` as a Swift package and link the
`AtomShared` product. Run `swift test` on macOS to test the form without sending
real feedback.

## Releases

The apps are released the same way: GitHub Actions chooses the version and pushes a
temporary tag, `ci/v1.7/<run>`; Xcode Cloud builds, signs and uploads the app; GitHub
does the rest through the App Store Connect API. They share:

| In `.github` | What it does |
| --- | --- |
| `workflows/apple-testflight.yml` | The **TestFlight** workflow of every app: the build, What to Test, the internal and external testers. |
| `workflows/apple-release.yml` | The whole **Release** workflow of Refine and Eval: TestFlight's internal testers, the App Store versions ready to submit, then a GitHub release with the Ad Hoc IPA and the notarized Mac app. |
| `workflows/apple-build.yml` | The Apple build alone, for the **Release** workflows that have more to do: BMS Pilot's adds Android and Windows, ZE Pilot's Android, Better YouTube's its own Mac app and AltStore PAL. |
| `actions/appstore` | `appstore.py`, which does all of this, for the jobs that call it themselves. |

A run first checks App Store Connect and Xcode Cloud, and stops with what to fix
before anything is built. The version follows the last `v*` tag, or the last version
Apple approved if it is higher. Nothing is submitted to App Review, and the commit is
only tagged at the end: **Re-run failed jobs** picks up where a run stopped.

The apps use `@main`, so a change merged here applies to the next run of each of them;
`check.yml` tests it first.

To set an app up:

1. **App Store Connect API key.** In App Store Connect, **Users and Access >
   Integrations**, create a team key with the **App Manager** role, or reuse another
   app's. In the app's repository, store its key ID, its issuer ID and the content of its
   `.p8` file in the secrets `ASC_KEY_ID`, `ASC_ISSUER_ID` and `ASC_PRIVATE_KEY`.
2. **Xcode Cloud.** One workflow, that only GitHub starts:
   - **Start Conditions:** **Tag Changes** alone, for custom tags beginning with `ci/`.
   - **Actions:** **Archive - iOS**, and **Archive - macOS** if there is a Mac app, with
     **TestFlight and App Store** deployment preparation.
   - **Post-Actions:** **Notarize** the macOS archive.
   - If App Store Connect already has builds, set **Xcode Cloud > Settings > Build
     Number** in App Store Connect above the highest one.
3. **TestFlight.** An internal group; for external testers, an external one and **Test
   Information** filled in.
4. **Devices.** At least one in the developer account, or Xcode Cloud exports no Ad Hoc
   IPA.
5. **Files.** Copy Refine's `.github/workflows` and `ci_scripts`, which gives the build
   the version its tag names. Xcode Cloud only runs `ci_scripts` from next to the Xcode
   project.
