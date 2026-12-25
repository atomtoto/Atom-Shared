#!/usr/bin/env python3
"""Tests for appstore.py, against git repositories made for the occasion and a fake App Store Connect.

    python3 .github/actions/appstore/test_appstore.py
"""

import base64
import contextlib
import http.server
import importlib.util
import io
import json
import os
import pathlib
import shutil
import subprocess
import tempfile
import threading
import unittest
import urllib.parse
import zipfile
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("appstore", HERE / "appstore.py")
appstore = importlib.util.module_from_spec(spec)
spec.loader.exec_module(appstore)


def run(*command, cwd=None, check=True):
    return subprocess.run(command, cwd=cwd, check=check, capture_output=True, text=True)


def folder(test):
    found = pathlib.Path(tempfile.mkdtemp())
    test.addCleanup(shutil.rmtree, found)
    return found


def new_key(directory):
    path = directory / "key.p8"
    run("openssl", "genpkey", "-algorithm", "EC", "-pkeyopt", "ec_paramgen_curve:P-256", "-out", str(path))
    return path


class Clock:
    """The time module's, where nothing takes any time but the waits."""
    now = 1_000_000.0

    def time(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class FakeAppStoreConnect:
    """A local server answering appstore.py's calls from canned answers, and noting every request. An
    answer is what to send back, a (status, answer) pair, or a function of the query giving either."""

    def __init__(self, test):
        self.answers = {}
        self.requests = []
        fake = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *arguments):
                pass

            def answer(self):
                path, _, query = self.path.partition("?")
                query = {key: values[0] for key, values in urllib.parse.parse_qs(query).items()}
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length)) if length else None
                fake.requests.append((self.command, path, query, body))
                found = fake.answers.get((self.command, path), (404, {"errors": [{"title": "Nothing here"}]}))
                if callable(found):
                    found = found(query)
                status, payload = found if isinstance(found, tuple) else (200, found)
                data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = do_PATCH = do_DELETE = answer

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True).start()
        test.addCleanup(self.server.server_close)
        test.addCleanup(self.server.shutdown)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"

        work = folder(test)
        self.output = work / "github-output"
        environment = {"ASC_KEY_ID": "KEY", "ASC_ISSUER_ID": "issuer", "ASC_PRIVATE_KEY": new_key(work).read_text(),
                       "ASC_PRIVATE_KEY_PATH": "", "GITHUB_OUTPUT": str(self.output), "GITHUB_ACTIONS": "",
                       "GITHUB_STEP_SUMMARY": "", "GITHUB_REF": "refs/heads/main", "GITHUB_REPOSITORY": "me/app",
                       "no_proxy": "127.0.0.1", "NO_PROXY": "127.0.0.1"}
        for patch in (mock.patch.dict(os.environ, environment), mock.patch.object(appstore, "API", self.url),
                      mock.patch.object(appstore, "time", Clock())):
            patch.start()
            test.addCleanup(patch.stop)

    def sent(self, method, path):
        return [body for verb, where, _, body in self.requests if (verb, where) == (method, path)]


def resource(kind, identifier, related=None, **attributes):
    return {"type": kind, "id": identifier, "attributes": attributes,
            "relationships": {name: {"data": {"type": "?", "id": target}} for name, target in (related or {}).items()}}


class Commands(unittest.TestCase):
    """An app called App on iOS and macOS, that Xcode Cloud and TestFlight are set up for."""

    def setUp(self):
        self.fake = FakeAppStoreConnect(self)
        self.answers = self.fake.answers
        self.answers.update({
            ("GET", "/v1/apps"): {"data": [resource("apps", "9", bundleId="me.app.beta", name="Another"),
                                           resource("apps", "1", bundleId="me.app", name="App")]},
            ("GET", "/v1/apps/1/ciProduct"): {"data": resource("ciProducts", "product")},
            ("GET", "/v1/ciProducts/product/workflows"): {"data": [self.workflow()]},
            ("GET", "/v1/ciProducts/product/buildRuns"): {"data": [resource("ciBuildRuns", "r", number=57)]},
            ("GET", "/v1/apps/1/appStoreVersions"): {"data": [
                resource("appStoreVersions", "ios", platform="IOS", versionString="1.6",
                         appVersionState="READY_FOR_DISTRIBUTION"),
                resource("appStoreVersions", "mac", platform="MAC_OS", versionString="1.6",
                         appVersionState="READY_FOR_DISTRIBUTION")]},
            ("GET", "/v1/builds"): {"data": []},
            ("GET", "/v1/betaGroups"): lambda query: {"data": [] if "filter[builds]" in query else [
                resource("betaGroups", "me", name="Me", isInternalGroup=True),
                resource("betaGroups", "friends", name="Friends", isInternalGroup=False)]},
            ("GET", "/v1/betaAppLocalizations"): {"data": [
                resource("betaAppLocalizations", "l", locale="fr-FR", description="An app", feedbackEmail="me@app")]},
            ("GET", "/v1/apps/1/betaAppReviewDetail"): {"data": resource(
                "betaAppReviewDetails", "d", contactFirstName="A", contactLastName="B", contactPhone="1",
                contactEmail="me@app")},
        })

    def workflow(self, identifier="w", pattern="ci/", audience="APP_STORE_ELIGIBLE", platforms=("IOS", "MACOS"),
                 **extra):
        return resource("ciWorkflows", identifier, name=f"Workflow {identifier}", isEnabled=True, tagStartCondition={
            "source": {"isAllMatch": False, "patterns": [{"pattern": pattern, "isPrefix": True}]}}, actions=[
            {"actionType": "ARCHIVE", "platform": platform, "buildDistributionAudience": audience}
            for platform in platforms], **extra)

    def call(self, *arguments):
        """What the command writes to $GITHUB_OUTPUT; its log is in self.log, its error raised."""
        self.log = io.StringIO()
        parsed = appstore.parse(arguments)
        with contextlib.redirect_stdout(self.log):
            parsed.run(appstore.Client(), parsed)
        outputs, lines = {}, iter(self.fake.output.read_text().splitlines() if self.fake.output.exists() else [])
        for line in lines:
            if "<<" in line.split("=")[0]:
                key, end = line.split("<<")
                outputs[key] = "\n".join(iter(lambda: next(lines), end))
            else:
                key, _, outputs[key] = line.partition("=")
        return outputs

    def repository(self, *history):
        """Moves to a repository with these commits, or tags for those that look like v1.6."""
        found = folder(self)
        run("git", "init", "-q", "-b", "main", cwd=found)
        for entry in history:
            if entry.startswith("v"):
                run("git", "tag", entry, cwd=found)
            else:
                run("git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", entry,
                    cwd=found)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(found)


class Prepare(Commands):
    def prepare(self, *arguments):
        return self.call("prepare", "--bundle-id", "me.app", *arguments)

    def test_a_release(self):
        self.repository("Start", "v1.5", "Older", "v1.6", "Publish v1.6 in the Mac appcast", "Bump a package",
                        "Add a thing")
        found = self.prepare("--mac", "--release", "--store", "app-store", "--notes=Better.")
        self.assertEqual(found, {
            "version": "1.7", "tag": "v1.7", "what_to_test": "Better.\n\n- Add a thing",
            "notes": "Better.\n\n### Changes\n\n- Add a thing\n\n"
                     "**Full Changelog**: https://github.com/me/app/compare/v1.6...v1.7"})

    def test_a_test(self):
        self.repository("Start", "v1.6", "Add a thing", "Fix a thing")
        self.assertEqual(self.prepare(), {"version": "1.7", "tag": "v1.7", "notes": "",
                                          "what_to_test": "- Fix a thing\n- Add a thing"})
        self.assertEqual(self.prepare("--notes=-verything")["what_to_test"], "-verything")

    def test_the_first_version(self):
        self.answers[("GET", "/v1/apps/1/appStoreVersions")] = {"data": [
            resource("appStoreVersions", "ios", platform="IOS", versionString="0.9",
                     appVersionState="PREPARE_FOR_SUBMISSION")]}
        self.repository("Start", "v0.0.1-rc.1")
        found = self.prepare("--release")
        self.assertEqual((found["version"], found["notes"]), ("1.0", "First release."))
        self.assertEqual(self.prepare("--three-part-version", "true", "--bump", "patch")["version"], "1.0.0")

    def test_starts_from_the_last_version_apple_approved(self):
        self.repository("Start", "v1.4", "Add a thing")
        self.assertEqual(self.prepare("--bump", "patch")["version"], "1.6.1")

    def test_releases_from_main_only(self):
        self.repository("Start")
        with mock.patch.dict(os.environ, GITHUB_REF="refs/heads/idea"):
            self.prepare()
            with self.assertRaisesRegex(appstore.ApiError, "from main"):
                self.prepare("--release")

    def test_refuses_to_release_nothing(self):
        self.repository("Start", "v1.6", "Publish v1.6 in the Mac appcast")
        self.assertEqual(self.prepare()["what_to_test"], "- No notable change since v1.6.")
        with self.assertRaisesRegex(appstore.ApiError, "Nothing changed on main since v1.6"):
            self.prepare("--release")

    def test_says_what_xcode_cloud_lacks(self):
        self.repository("Start")
        for workflows, message in (
                ([self.workflow(pattern="v")], "beginning with ci/"),
                ([self.workflow("a"), self.workflow("b")], "Workflow a, Workflow b"),
                ([self.workflow(audience="INTERNAL_ONLY")], "Archive - iOS action .* TestFlight and App Store"),
                ([self.workflow(platforms=["IOS"])], "no Archive - macOS action")):
            with self.subTest(message):
                self.answers[("GET", "/v1/ciProducts/product/workflows")] = {"data": workflows}
                with self.assertRaisesRegex(appstore.ApiError, message):
                    self.prepare("--mac")
        self.prepare()
        del self.answers[("GET", "/v1/apps/1/ciProduct")]
        with self.assertRaisesRegex(appstore.ApiError, "not set up"):
            self.prepare()

    def test_says_when_xcode_cloud_also_starts_by_itself(self):
        self.repository("Start")
        self.prepare()
        self.assertNotIn("::warning::", self.log.getvalue())
        self.assertIn("### TestFlight 1.7\n\nFollows 1.6.\n", self.log.getvalue())
        self.answers[("GET", "/v1/ciProducts/product/workflows")]["data"] += [
            self.workflow("main", pattern="none", branchStartCondition={"source": {"isAllMatch": True}}),
            self.workflow("tags", pattern="v"), self.workflow("pull", pattern="none")]
        self.prepare()
        self.assertRegex(self.log.getvalue(), r"\(Workflow main, Workflow tags\).*compute hours")

    def test_says_what_external_testers_lack(self):
        self.repository("Start")
        self.prepare("--testers", "external")
        self.answers[("GET", "/v1/betaAppLocalizations")] = {"data": []}
        del self.answers[("GET", "/v1/apps/1/betaAppReviewDetail")]
        self.prepare()
        with self.assertRaisesRegex(appstore.ApiError, "Feedback Email.*contact"):
            self.prepare("--testers", "external")

    def test_waits_for_a_version_apple_holds(self):
        self.repository("Start")
        self.answers[("GET", "/v1/apps/1/appStoreVersions")]["data"].append(
            resource("appStoreVersions", "held", platform="MAC_OS", versionString="1.7", appVersionState="IN_REVIEW"))
        self.prepare("--release", "--mac")
        self.prepare("--release", "--store", "notarization")
        with self.assertRaisesRegex(appstore.ApiError, r"macOS 1.7 is with Apple \(in review\)"):
            self.prepare("--release", "--mac", "--store", "app-store")

    def test_gives_the_app_its_mac_platform(self):
        self.repository("Start")
        self.answers[("GET", "/v1/apps/1/appStoreVersions")] = {"data": []}
        self.answers[("POST", "/v1/appStoreVersions")] = (201, {"data": resource("appStoreVersions", "new")})
        self.prepare()
        self.assertEqual(self.fake.sent("POST", "/v1/appStoreVersions"), [])
        self.prepare("--mac")
        self.assertEqual([body["data"]["attributes"] for body in self.fake.sent("POST", "/v1/appStoreVersions")],
                         [{"platform": "MAC_OS", "versionString": "1.0"}])

    def test_warns_about_a_build_number_apple_would_refuse(self):
        self.repository("Start")
        numbers = {"IOS": {"1.6": "90", "1.7": "12"}, "MAC_OS": {"1.6": "58"}}
        self.answers[("GET", "/v1/builds")] = lambda query: {"data": [
            resource("builds", version, version=number)
            for version, number in numbers[query["filter[preReleaseVersion.platform]"]].items()
            if query.get("filter[preReleaseVersion.version]", version) == version]}
        # The next one is 58: above iOS 1.7's 12, whatever 1.6 had, but not above the Mac's 58.
        self.prepare()
        self.assertNotIn("::warning::", self.log.getvalue())
        self.prepare("--mac")
        self.assertRegex(self.log.getvalue(), "next build 58, .* macOS build 58 .* at least 59")


class CloudBuild(Commands):
    def setUp(self):
        super().setUp()
        self.answers.update({
            ("GET", "/v1/ciProducts/product/buildRuns"): {
                "data": [resource("ciBuildRuns", "r2", {"sourceBranchOrTag": "t2"}, number=59),
                         resource("ciBuildRuns", "r1", {"sourceBranchOrTag": "t1"}, number=58)],
                "included": [resource("scmGitReferences", f"t{number}", name=f"ci/v1.7/{number}-1",
                                      canonicalName=f"refs/tags/ci/v1.7/{number}-1") for number in (1, 2)]},
            ("GET", "/v1/ciBuildRuns/r1"): {"data": resource(
                "ciBuildRuns", "r1", number=58, executionProgress="COMPLETE", completionStatus="SUCCEEDED")},
            ("GET", "/v1/ciBuildRuns/r1/actions"): {"data": [
                resource("ciBuildActions", identifier, name=f"Archive - {name}", actionType="ARCHIVE",
                         completionStatus="SUCCEEDED") for identifier, name in (("ios", "iOS"), ("mac", "macOS"))]},
            ("GET", "/v1/ciBuildRuns/r1/builds"): {"data": [{"type": "builds", "id": "b1"},
                                                            {"type": "builds", "id": "b2"}]},
        })
        self.uploaded("1.7")

    def uploaded(self, version):
        self.answers[("GET", "/v1/builds")] = {
            "data": [resource("builds", "b1", {"preReleaseVersion": "p1"}, version="58"),
                     resource("builds", "b2", {"preReleaseVersion": "p2"}, version="58")],
            "included": [resource("preReleaseVersions", "p1", platform="IOS", version=version),
                         resource("preReleaseVersions", "p2", platform="MAC_OS", version=version)]}

    def build(self, *arguments, tag="ci/v1.7/1-1"):
        return self.call("cloud-build", "--bundle-id", "me.app", "--tag", tag, "--version", "1.7", *arguments)

    def test_follows_the_build_of_its_tag(self):
        self.assertEqual(self.build("--mac"), {"run_id": "r1", "ios_build": "58", "mac_build": "58"})
        asked = {path: query for _, path, query, _ in self.fake.requests}
        # With an include, the run's list comes back without the builds' attributes.
        self.assertNotIn("include", asked["/v1/ciBuildRuns/r1/builds"])
        self.assertEqual(asked["/v1/builds"]["filter[id]"], "b1,b2")

    def test_leaves_a_mac_build_nobody_asked_for(self):
        self.assertEqual(self.build(), {"run_id": "r1", "ios_build": "58"})

    def test_refuses_another_version(self):
        self.uploaded("1.0")
        with self.assertRaisesRegex(appstore.ApiError, "built iOS 1.0, not 1.7: is ci_post_clone.sh"):
            self.build()

    def test_says_which_platform_is_missing(self):
        for part in ("data", "included"):
            self.answers[("GET", "/v1/builds")][part].pop()
        with self.assertRaisesRegex(appstore.ApiError, "no macOS build"):
            self.build("--mac")

    def test_says_why_an_archive_failed(self):
        self.answers[("GET", "/v1/ciBuildRuns/r1")]["data"]["attributes"]["completionStatus"] = "FAILED"
        self.answers[("GET", "/v1/ciBuildRuns/r1/actions")]["data"][1]["attributes"]["completionStatus"] = "FAILED"
        self.answers[("GET", "/v1/ciBuildActions/mac/issues")] = {"data": [
            resource("ciIssues", "i1", issueType="WARNING", message="Something is deprecated."),
            resource("ciIssues", "i2", issueType="ERROR", message="The bundle version must be higher.")]}
        with self.assertRaisesRegex(appstore.ApiError, "build 58 failed. Archive - macOS failed: The bundle version"):
            self.build("--mac")

    def test_accepts_a_build_whose_post_action_failed(self):
        self.answers[("GET", "/v1/ciBuildRuns/r1")]["data"]["attributes"]["completionStatus"] = "FAILED"
        self.assertEqual(self.build()["ios_build"], "58")
        self.assertIn("a post-action failed", self.log.getvalue())

    def test_gives_up_on_a_build_that_never_starts(self):
        with self.assertRaisesRegex(appstore.ApiError, "no build for ci/v1.7/3-1 within 15 minutes.*re-run this job"):
            self.build(tag="ci/v1.7/3-1")


class Files(Commands):
    def zipped(self, **entries):
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w") as archive:
            for name, content in entries.items():
                archive.writestr(name, content)
        return data.getvalue()

    def listed(self, *artifacts):
        """The artifacts of both archives: (action, type, file name, content)."""
        self.answers[("GET", "/v1/ciBuildRuns/r1/actions")] = {"data": [
            resource("ciBuildActions", "mac", name="Archive - macOS", actionType="ARCHIVE"),
            resource("ciBuildActions", "ios", name="Archive - iOS", actionType="ARCHIVE"),
            resource("ciBuildActions", "tests", name="Test - iOS", actionType="TEST")]}
        for action in ("ios", "mac"):
            self.answers[("GET", f"/v1/ciBuildActions/{action}/artifacts")] = {"data": [
                resource("ciArtifacts", name, fileType=kind, fileName=name,
                         downloadUrl=f"{self.fake.url}/files/{urllib.parse.quote(name)}")
                for where, kind, name, _ in artifacts if where == action]}
        for _, _, name, content in artifacts:
            self.answers[("GET", f"/files/{urllib.parse.quote(name)}")] = content

    def files(self, *arguments):
        into = folder(self) / "files"
        self.call("files", "--run-id", "r1", "--directory", str(into), *arguments)
        return into

    def test_downloads_the_ad_hoc_ipa_and_the_mac_app(self):
        ipa = self.zipped(**{"Payload/App.app/Info.plist": "plist"})
        # Xcode Cloud zips the app in a folder; its frameworks have symbolic links.
        source = folder(self)
        framework = source / "App 1.7/App.app/Contents/Frameworks/A.framework"
        (framework / "Versions/A").mkdir(parents=True)
        (framework / "Versions/A/A").write_text("binary")
        (framework / "A").symlink_to("Versions/A/A")
        (source / "App 1.7" / "Summary.plist").write_text("summary")
        run("zip", "-qry", "mac.zip", "App 1.7", cwd=source)
        self.listed(
            ("mac", "ARCHIVE_EXPORT", "App macOS Ad Hoc.zip", self.zipped(**{"App/App.pkg": "pkg"})),
            ("mac", "STAPLED_NOTARIZED_ARCHIVE", "App Notarized.zip", (source / "mac.zip").read_bytes()),
            ("ios", "ARCHIVE_EXPORT", "App App Store.zip", b"not this one"),
            ("ios", "ARCHIVE_EXPORT", "App Release Testing.zip", self.zipped(**{"App/App.ipa": ipa, "App/x": "x"})))
        into = self.files("--mac")
        self.assertEqual((into / "ios-adhoc.ipa").read_bytes(), ipa)
        self.assertNotIn("/files/App%20App%20Store.zip", [path for _, path, _, _ in self.fake.requests])
        run("unzip", "-q", "macos.zip", cwd=into)
        self.assertEqual(sorted(path.name for path in into.iterdir()), ["App.app", "ios-adhoc.ipa", "macos.zip"])
        self.assertEqual(os.readlink(into / "App.app/Contents/Frameworks/A.framework/A"), "Versions/A/A")

    def test_keeps_a_mac_app_that_is_no_zip(self):
        self.listed(("mac", "STAPLED_NOTARIZED_ARCHIVE", "App 1.7.DMG", b"image"),
                    ("ios", "ARCHIVE_EXPORT", "App Ad Hoc.ipa", self.zipped(**{"Payload/App.app/Info.plist": "plist"})))
        self.assertEqual((self.files("--mac") / "macos.dmg").read_bytes(), b"image")

    def test_says_what_xcode_cloud_did_not_make(self):
        self.listed(("ios", "ARCHIVE_EXPORT", "App App Store.zip", b""))
        with self.assertRaisesRegex(appstore.ApiError, "no Ad Hoc IPA: .* registered device .* Mac app: .* Notarize"):
            self.files("--mac")
        with self.assertRaisesRegex(appstore.ApiError, "no Ad Hoc IPA"):
            self.files()


class Distribute(Commands):
    def setUp(self):
        super().setUp()
        self.answers.update({
            ("GET", "/v1/builds"): lambda query: {
                "data": [resource("builds", query["filter[preReleaseVersion.platform]"], {"preReleaseVersion": "p"},
                                  version="58", processingState="VALID")],
                "included": [resource("preReleaseVersions", "p", version="1.7")]},
            ("POST", "/v1/betaBuildLocalizations"): (201, {"data": resource("betaBuildLocalizations", "new")}),
            ("PATCH", "/v1/betaBuildLocalizations/old"): {"data": resource("betaBuildLocalizations", "old")},
            ("POST", "/v1/betaAppReviewSubmissions"): (201, {"data": resource(
                "betaAppReviewSubmissions", "s", betaReviewState="WAITING_FOR_REVIEW")}),
            ("POST", "/v1/appStoreVersions"): (201, {"data": resource("appStoreVersions", "new")}),
            ("PATCH", "/v1/appStoreVersions/old"): {"data": resource("appStoreVersions", "old")},
        })
        for build in ("IOS", "MAC_OS"):
            self.answers[("POST", f"/v1/builds/{build}/relationships/betaGroups")] = (204, b"")
        for version in ("old", "new"):
            self.answers[("PATCH", f"/v1/appStoreVersions/{version}/relationships/build")] = (204, b"")

    def store(self, **states):
        """The versions App Store Connect has, 1.6 unless they are new: a state for each platform."""
        def answer(query):
            return {"data": [
                resource("appStoreVersions", "old", platform=platform, versionString="1.6", appVersionState=state)
                for platform, state in states.items() if query["filter[platform]"] == platform]}
        self.answers[("GET", "/v1/apps/1/appStoreVersions")] = answer

    def distribute(self, *arguments):
        self.call("distribute", "--bundle-id", "me.app", *arguments)
        return self.log.getvalue()

    def given(self, method, path):
        """The attributes these requests gave."""
        return [body["data"]["attributes"] for body in self.fake.sent(method, path)]

    def groups(self, build):
        return [group["id"] for body in self.fake.sent("POST", f"/v1/builds/{build}/relationships/betaGroups")
                for group in body["data"]]

    def test_hands_the_builds_to_the_internal_testers(self):
        self.answers[("GET", "/v1/builds/MAC_OS/betaBuildLocalizations")] = {"data": [
            resource("betaBuildLocalizations", "old", locale="fr-FR")]}
        self.distribute("--version", "1.7", "--ios-build", "58", "--mac-build", "58", "--what-to-test=- A thing\n")
        self.assertEqual((self.groups("IOS"), self.groups("MAC_OS")), (["me"], ["me"]))
        self.assertEqual(self.given("POST", "/v1/betaBuildLocalizations"),
                         [{"locale": "fr-FR", "whatsNew": "- A thing"}])
        self.assertEqual(self.given("PATCH", "/v1/betaBuildLocalizations/old"), [{"whatsNew": "- A thing"}])
        self.assertEqual(self.fake.sent("POST", "/v1/betaAppReviewSubmissions"), [])
        self.assertEqual(self.fake.sent("POST", "/v1/appStoreVersions"), [])

    def test_hands_them_to_external_testers_too(self):
        log = self.distribute("--version", "1.7", "--ios-build", "58", "--mac-build", "", "--testers", "external")
        self.assertEqual((self.groups("IOS"), self.groups("MAC_OS")), (["me", "friends"], []))
        self.assertEqual(self.fake.sent("POST", "/v1/betaAppReviewSubmissions")[0]["data"]["relationships"],
                         {"build": {"data": {"type": "builds", "id": "IOS"}}})
        self.assertIn("Beta App Review: waiting for review", log)

    def test_hands_out_the_newest_builds(self):
        log = self.distribute("--latest", "true", "--mac", "true", "--testers", "external")
        self.assertIn("### iOS 1.7 (58)", log)
        self.assertEqual(self.groups("MAC_OS"), ["me", "friends"])
        self.answers[("GET", "/v1/builds")] = {"data": []}
        self.assertIn("::notice::TestFlight has no iOS build", self.distribute("--latest", "--testers", "external"))

    def test_picks_the_groups_it_is_told_to(self):
        self.answers[("GET", "/v1/betaGroups")] = lambda query: {"data": [] if "filter[builds]" in query else [
            resource("betaGroups", "a", name="All builds", isInternalGroup=True, hasAccessToAllBuilds=True),
            resource("betaGroups", "b", name="Others", isInternalGroup=True),
            resource("betaGroups", "c", name="Club", isInternalGroup=False),
            resource("betaGroups", "d", name="Press", isInternalGroup=False)]}
        with self.assertRaisesRegex(appstore.ApiError, r"several external TestFlight groups \(Club, Press\)"):
            self.distribute("--latest", "--testers", "external")
        with self.assertRaisesRegex(appstore.ApiError, "No internal TestFlight group is named Nobody"):
            self.distribute("--latest", "--internal-groups", "Nobody")
        log = self.distribute("--latest", "--testers", "external", "--internal-groups", "All builds, Others",
                              "--external-groups", "Press")
        self.assertIn("All builds: gets every build by itself", log)
        self.assertEqual(self.groups("IOS"), ["b", "d"])

    def test_a_conflict_is_only_harmless_when_the_work_is_done(self):
        conflict = (409, {"errors": [{"title": "Conflict", "detail": "The build can't be tested."}]})
        self.answers[("POST", "/v1/builds/IOS/relationships/betaGroups")] = conflict
        with self.assertRaisesRegex(appstore.ApiError, "The build can't be tested"):
            self.distribute("--latest")
        self.answers[("POST", "/v1/builds/IOS/relationships/betaGroups")] = (204, b"")
        self.answers[("POST", "/v1/betaAppReviewSubmissions")] = conflict
        with self.assertRaisesRegex(appstore.ApiError, "The build can't be tested"):
            self.distribute("--latest", "--testers", "external")
        self.answers[("GET", "/v1/builds/IOS/betaAppReviewSubmission")] = {"data": resource(
            "betaAppReviewSubmissions", "s", betaReviewState="APPROVED")}
        self.assertIn("Beta App Review: approved", self.distribute("--latest", "--testers", "external"))

    def test_creates_the_versions_to_submit(self):
        self.store(IOS="READY_FOR_DISTRIBUTION", MAC_OS="READY_FOR_DISTRIBUTION")
        self.distribute("--version", "1.7", "--ios-build", "58", "--mac-build", "58", "--store", "app-store")
        self.assertEqual(self.given("POST", "/v1/appStoreVersions"),
                         [{"platform": "IOS", "versionString": "1.7"}, {"platform": "MAC_OS", "versionString": "1.7"}])
        self.assertEqual(self.fake.sent("PATCH", "/v1/appStoreVersions/new/relationships/build"),
                         [{"data": {"type": "builds", "id": "IOS"}}, {"data": {"type": "builds", "id": "MAC_OS"}}])

    def test_creates_the_version_to_notarize(self):
        self.store()
        self.distribute("--version", "1.7", "--ios-build", "58", "--store", "notarization")
        self.assertEqual(self.given("POST", "/v1/appStoreVersions"),
                         [{"platform": "IOS", "versionString": "1.7", "reviewType": "NOTARIZATION"}])

    def test_renames_a_version_never_submitted(self):
        self.store(IOS="PREPARE_FOR_SUBMISSION")
        self.distribute("--version", "1.7", "--ios-build", "58", "--store", "app-store")
        self.assertEqual(self.fake.sent("POST", "/v1/appStoreVersions"), [])
        self.assertEqual(self.given("PATCH", "/v1/appStoreVersions/old"), [{"versionString": "1.7"}])
        self.assertEqual(len(self.fake.sent("PATCH", "/v1/appStoreVersions/old/relationships/build")), 1)

    def test_one_platform_does_not_hold_the_other_back(self):
        self.store(IOS="WAITING_FOR_REVIEW", MAC_OS="PREPARE_FOR_SUBMISSION")
        with self.assertRaisesRegex(appstore.ApiError, "^iOS 1.6 is with Apple"):
            self.distribute("--version", "1.7", "--ios-build", "58", "--mac-build", "58", "--store", "app-store")
        self.assertEqual(self.fake.sent("PATCH", "/v1/appStoreVersions/old/relationships/build"),
                         [{"data": {"type": "builds", "id": "MAC_OS"}}])

    def test_waits_for_the_build_to_be_processed(self):
        def build(state):
            return {"data": [resource("builds", "IOS", version="58", processingState=state)] if state else []}

        states = iter([None, "PROCESSING", "PROCESSING", "VALID"])
        self.answers[("GET", "/v1/builds")] = lambda query: build(next(states))
        self.assertIn("iOS 1.7 (58): not listed yet.\niOS 1.7 (58): processing.\n###",
                      self.distribute("--version", "1.7", "--ios-build", "58"))
        for state, message in (("INVALID", "rejected iOS 1.7"), ("PROCESSING", "still processing")):
            self.answers[("GET", "/v1/builds")] = build(state)
            with self.assertRaisesRegex(appstore.ApiError, message):
                self.distribute("--version", "1.7", "--ios-build", "58")

    def test_needs_builds(self):
        with self.assertRaisesRegex(appstore.ApiError, "distribute needs"):
            self.distribute("--version", "1.7", "--ios-build", "")


class Accepted(Commands):
    def test_finds_the_newest_accepted_version(self):
        versions = [resource("appStoreVersions", "v5", {"alternativeDistributionPackage": "adp5"}, versionString="1.5",
                             createdDate="2026-10-01"),
                    resource("appStoreVersions", "v6", versionString="1.6", createdDate="2026-11-01"),
                    resource("appStoreVersions", "v7", versionString="1.7", createdDate="2026-12-01")]
        self.answers[("GET", "/v1/apps/1/appStoreVersions")] = lambda query: {"data": [
            version for version in versions
            if query.get("filter[versionString]") in (None, version["attributes"]["versionString"])]}
        self.answers[("GET", "/v1/appStoreVersions/v6/alternativeDistributionPackage")] = {"data": {"id": "adp6"}}
        accepted = ("accepted", "--bundle-id", "me.app")
        self.assertEqual(self.call(*accepted), {"version": "1.6", "adp_id": "adp6"})
        self.assertEqual(self.call(*accepted, "--version", "1.5"), {"version": "1.5", "adp_id": "adp5"})
        self.fake.output.unlink()
        self.assertEqual(self.call(*accepted, "--version", "1.7"), {})


class Talking(Commands):
    def test_asks_again_when_app_store_connect_fails(self):
        answers = iter([(500, b"oops"), (429, {}), {"data": [resource("apps", "1", bundleId="me.app")]}])
        self.answers[("GET", "/v1/apps")] = lambda query: next(answers)
        self.assertEqual(appstore.Client().get("/v1/apps")["data"][0]["id"], "1")
        self.answers[("GET", "/v1/apps")] = (500, b"oops")
        with self.assertRaisesRegex(appstore.ApiError, "answered 500 to GET /v1/apps: oops"):
            appstore.Client().get("/v1/apps")
        self.assertEqual(len(self.fake.requests), 3 + len(appstore.RETRY_DELAYS) + 1)

    def test_says_when_it_cannot_be_reached(self):
        self.fake.server.shutdown()
        self.fake.server.server_close()
        with self.assertRaisesRegex(appstore.ApiError, "Could not reach App Store Connect"):
            appstore.Client().get("/v1/apps")

    def test_follows_the_pages_of_a_list(self):
        following = {"next": f"{self.fake.url}/v1/things?page=2"}
        self.answers[("GET", "/v1/things")] = lambda query: {
            "data": [query.get("page", "1")], "links": {} if query.get("page") else following}
        self.assertEqual(appstore.Client().get_all("/v1/things"), ["1", "2"])

    def test_wants_an_app_of_that_name_exactly(self):
        with self.assertRaisesRegex(appstore.ApiError, "no app me.ap "):
            appstore.find_app(appstore.Client(), "me.ap")

    def test_says_which_secrets_are_missing(self):
        with mock.patch.dict(os.environ, ASC_KEY_ID="", ASC_PRIVATE_KEY=""):
            with self.assertRaisesRegex(appstore.ApiError, "^ASC_KEY_ID, ASC_PRIVATE_KEY empty"):
                appstore.Client()

    def test_an_error_is_an_annotation_of_one_line(self):
        self.answers[("GET", "/v1/apps")] = (403, {"errors": [{"title": "Sign\nit", "detail": "It changed."}]})
        for actions, redirect, begins in (("true", contextlib.redirect_stdout, "::error::"),
                                          ("", contextlib.redirect_stderr, "appstore.py: ")):
            with mock.patch.dict(os.environ, GITHUB_ACTIONS=actions):
                with redirect(io.StringIO()) as said:
                    self.assertEqual(appstore.main(["accepted", "--bundle-id", "me.app"]), 1)
            self.assertEqual(said.getvalue(),
                             begins + "App Store Connect answered 403 to GET /v1/apps: Sign it: It changed.\n")


class Token(unittest.TestCase):
    def test_verifies_with_the_public_key(self):
        work = folder(self)
        key, public = new_key(work), work / "public.pem"
        run("openssl", "pkey", "-in", str(key), "-pubout", "-out", str(public))

        token = appstore.token("ABC123", "issuer", key, now=1000)
        header, payload, signature = token.split(".")
        decode = lambda part: base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))
        self.assertEqual(json.loads(decode(header)), {"alg": "ES256", "kid": "ABC123", "typ": "JWT"})
        self.assertEqual(json.loads(decode(payload)),
                         {"iss": "issuer", "iat": 1000, "exp": 1900, "aud": "appstoreconnect-v1"})

        raw = decode(signature)
        self.assertEqual(len(raw), 64)

        def integer(value):
            data = value.to_bytes(33, "big").lstrip(b"\0")
            data = b"\0" + data if data[0] & 0x80 else data
            return b"\x02" + bytes([len(data)]) + data

        body = integer(int.from_bytes(raw[:32], "big")) + integer(int.from_bytes(raw[32:], "big"))
        (work / "signature").write_bytes(b"\x30" + bytes([len(body)]) + body)
        (work / "message").write_text(f"{header}.{payload}")
        result = run("openssl", "dgst", "-sha256", "-verify", str(public), "-signature", str(work / "signature"),
                     str(work / "message"), check=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_der_with_short_integers(self):
        der = bytes([0x30, 6, 0x02, 1, 5, 0x02, 1, 7])
        self.assertEqual(appstore.der_to_raw(der), (5).to_bytes(32, "big") + (7).to_bytes(32, "big"))


class Texts(unittest.TestCase):
    def test_versions(self):
        for latest, bump, three_parts, expected in (
                ("1.6", "minor", False, "1.7"), ("1.6", "patch", False, "1.6.1"), ("1.6.1", "patch", False, "1.6.2"),
                ("1.6.1", "minor", False, "1.7"), ("1.9", "minor", False, "1.10"), ("1.6", "major", False, "2.0"),
                ("1.2.3", "patch", True, "1.2.4"), ("1.2.3", "minor", True, "1.3.0"), ("1.2.3", "major", True, "2.0.0"),
                ("", "patch", False, "1.0"), ("", "major", True, "1.0.0")):
            with self.subTest(latest=latest, bump=bump):
                self.assertEqual(appstore.next_version(latest, bump, three_parts), expected)

    def test_the_highest_version_is_not_the_last_in_the_alphabet(self):
        states = {"1.9": "READY_FOR_DISTRIBUTION", "1.10": "REPLACED_WITH_NEW_VERSION", "2.0": "PREPARE_FOR_SUBMISSION"}
        self.assertEqual(appstore.approved_version([
            resource("appStoreVersions", version, versionString=version, appVersionState=state)
            for version, state in states.items()]), "1.10")

    def test_what_to_test_fits(self):
        self.assertEqual(appstore.trim_what_to_test(" - One\n"), "- One")
        trimmed = appstore.trim_what_to_test("\n".join(f"- Change {number}" for number in range(1000)))
        self.assertLessEqual(len(trimmed), appstore.WHAT_TO_TEST_LIMIT)
        self.assertRegex(trimmed, r"\n- Change \d+\n…$")


if __name__ == "__main__":
    unittest.main(verbosity=1)
