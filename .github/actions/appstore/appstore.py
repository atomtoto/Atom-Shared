#!/usr/bin/env python3
"""App Store Connect and Xcode Cloud, for the apps' TestFlight and Release workflows.

    appstore.py prepare --bundle-id atomtoto.Refine --mac --release --store app-store
        checks what the run needs from App Store Connect and Xcode Cloud, saying what to fix, then
        chooses the version and writes the notes: version, tag, notes, what_to_test
    appstore.py cloud-build --bundle-id atomtoto.Refine --mac --tag ci/v1.6/123-1 --version 1.6
        waits for the Xcode Cloud build that tag started: run_id, ios_build, mac_build
    appstore.py files --mac --run-id <id> --directory DIR
        downloads that build's Ad Hoc IPA (ios-adhoc.ipa) and its notarized Mac app (macos.zip)
    appstore.py distribute --bundle-id atomtoto.Refine --version 1.6 --ios-build 58 --mac-build 58
        hands the builds to TestFlight's internal testers, to external ones too with --testers
        external, and with --store to the versions to submit; --latest takes the newest builds
        TestFlight has instead of waiting for these
    appstore.py accepted --bundle-id atomtoto.BetterYouTube
        finds the newest version Apple accepted for alternative distribution: version, adp_id

What a command finds is written to $GITHUB_OUTPUT under the names above. Nothing is ever submitted
to App Review: --store leaves a version ready, with its build, for its owner to submit.

The key is an App Store Connect API key: ASC_KEY_ID, ASC_ISSUER_ID, and the .p8 itself in
ASC_PRIVATE_KEY or at ASC_PRIVATE_KEY_PATH. README.md → Releases says how to set everything up.
"""

import argparse
import atexit
import base64
import http.client
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile

API = "https://api.appstoreconnect.apple.com"
SETUP = "https://github.com/atomtoto/Atom-Shared#releases"
PLATFORM_NAMES = {"IOS": "iOS", "MAC_OS": "macOS"}
# Xcode Cloud's archive platforms, named as App Store Connect names builds.
ARCHIVE_PLATFORMS = {"IOS": "IOS", "MACOS": "MAC_OS"}
ARCHIVE_DESTINATIONS = {"ANY_IOS_DEVICE": "IOS", "ANY_MAC": "MAC_OS"}
# What the tags GitHub pushes look like: to start an Xcode Cloud build, and to mark a release.
CLOUD_TAG_SAMPLE = "ci/v1.0/1-1"
RELEASE_TAG_SAMPLE = "v1.0"
WHAT_TO_TEST_LIMIT = 4000
# How long to wait before asking again when App Store Connect fails, in seconds.
RETRY_DELAYS = (5, 15, 30, 60, 120)
# Builds App Store Connect refused while processing them.
BUILD_REJECTED = ("FAILED", "INVALID")
# Versions Apple approved: their number is spent, and TestFlight takes no new build for it.
CLOSED_STATES = frozenset({
    "ACCEPTED",
    "DEVELOPER_REMOVED_FROM_SALE",
    "PENDING_APPLE_RELEASE",
    "PENDING_DEVELOPER_RELEASE",
    "PREORDER_READY_FOR_SALE",
    "PROCESSING_FOR_APP_STORE",
    "PROCESSING_FOR_DISTRIBUTION",
    "READY_FOR_DISTRIBUTION",
    "READY_FOR_SALE",
    "REMOVED_FROM_SALE",
    "REPLACED_WITH_NEW_VERSION",
})
# Versions that still take another build and another number.
EDITABLE_STATES = frozenset({
    "DEVELOPER_REJECTED",
    "INVALID_BINARY",
    "METADATA_REJECTED",
    "PREPARE_FOR_SUBMISSION",
    "READY_FOR_REVIEW",
    "REJECTED",
})
# Versions Apple holds: nothing changes until it answers.
REVIEW_STATES = frozenset({
    "IN_REVIEW",
    "PENDING_CONTRACT",
    "WAITING_FOR_EXPORT_COMPLIANCE",
    "WAITING_FOR_REVIEW",
})


class ApiError(Exception):
    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


# --- Authentication ---------------------------------------------------------------------------

def b64url(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def der_to_raw(signature, size=32):
    """An ECDSA signature as openssl writes it (DER) to the r‖s form JWT uses."""
    def read_length(data, index):
        length = data[index]
        index += 1
        if length & 0x80:
            count = length & 0x7F
            length = int.from_bytes(data[index:index + count], "big")
            index += count
        return length, index

    if signature[0] != 0x30:
        raise ValueError("not a DER sequence")
    _, index = read_length(signature, 1)
    numbers = []
    for _ in range(2):
        if signature[index] != 0x02:
            raise ValueError("not a DER integer")
        length, index = read_length(signature, index + 1)
        numbers.append(int.from_bytes(signature[index:index + length], "big"))
        index += length
    return b"".join(number.to_bytes(size, "big") for number in numbers)


def token(key_id, issuer_id, key_path, now=None):
    """A JWT for the API, signed ES256 by openssl: the standard library has no elliptic curves."""
    now = int(now if now is not None else time.time())
    header = {"alg": "ES256", "kid": key_id, "typ": "JWT"}
    payload = {"iss": issuer_id, "iat": now, "exp": now + 15 * 60, "aud": "appstoreconnect-v1"}
    signing_input = ".".join(
        b64url(json.dumps(part, separators=(",", ":")).encode()) for part in (header, payload)
    ).encode()
    result = subprocess.run(
        ["openssl", "dgst", "-sha256", "-sign", str(key_path)],
        input=signing_input, capture_output=True,
    )
    if result.returncode != 0:
        raise ApiError(f"openssl could not sign with the App Store Connect key: {result.stderr.decode().strip()}")
    return signing_input.decode() + "." + b64url(der_to_raw(result.stdout))


def summarise(detail):
    """The errors App Store Connect gave, in one line."""
    try:
        errors = json.loads(detail).get("errors") or []
    except (ValueError, AttributeError):
        return " ".join(detail.split())[:500]
    return " ".join(f"{error.get('title', '')}: {error.get('detail', '')}".strip(": ") for error in errors)


class Client:
    def __init__(self):
        self.key_id = os.environ.get("ASC_KEY_ID", "").strip()
        self.issuer_id = os.environ.get("ASC_ISSUER_ID", "").strip()
        self.key_path = os.environ.get("ASC_PRIVATE_KEY_PATH", "").strip()
        key = os.environ.get("ASC_PRIVATE_KEY", "").strip()
        missing = [name for name, value in (("ASC_KEY_ID", self.key_id), ("ASC_ISSUER_ID", self.issuer_id),
                                            ("ASC_PRIVATE_KEY", self.key_path or key)) if not value]
        if missing:
            raise ApiError(f"{', '.join(missing)} empty: the repository's secrets must hold an App Store Connect "
                           f"API key ({SETUP}).")
        if not self.key_path:
            with tempfile.NamedTemporaryFile("w", suffix=".p8", delete=False) as handle:
                handle.write(key + "\n")
            os.chmod(handle.name, 0o600)
            atexit.register(lambda: os.path.exists(handle.name) and os.unlink(handle.name))
            self.key_path = handle.name
        self._token = None
        self._token_time = 0

    def authorization(self):
        if not self._token or time.time() - self._token_time > 10 * 60:
            self._token = token(self.key_id, self.issuer_id, self.key_path)
            self._token_time = time.time()
        return f"Bearer {self._token}"

    def request(self, method, path, query=None, body=None):
        """The decoded answer; None for a GET of something that doesn't exist."""
        url = path if "://" in path else API + path
        if query:
            url += "?" + urllib.parse.urlencode(query, safe="[],")
        data = json.dumps(body).encode() if body is not None else None
        for delay in (*RETRY_DELAYS, None):
            request = urllib.request.Request(url, data=data, method=method)
            request.add_header("Authorization", self.authorization())
            if data is not None:
                request.add_header("Content-Type", "application/json")
            try:
                with urllib.request.urlopen(request, timeout=60) as response:
                    payload = response.read()
                    return json.loads(payload) if payload else {}
            except urllib.error.HTTPError as error:
                if error.code == 404 and method == "GET":
                    return None
                detail = summarise(error.read().decode(errors="replace"))
                if error.code == 401:
                    detail += " Are the key, its ID and its issuer ID those of the same App Store Connect API key?"
                problem = ApiError(f"App Store Connect answered {error.code} to {method} {path}: {detail}", error.code)
                if error.code not in (429, 500, 502, 503, 504) or delay is None:
                    raise problem from None
            except (OSError, http.client.HTTPException) as error:
                problem = ApiError(f"Could not reach App Store Connect: {error}")
                if delay is None:
                    raise problem from None
            time.sleep(delay)

    def get(self, path, query=None):
        return self.request("GET", path, query)

    def get_all(self, path, query=None):
        """Every item of a paged list, following its next links."""
        page = self.get(path, {"limit": 200, **(query or {})})
        items = []
        while page:
            items += page.get("data") or []
            following = (page.get("links") or {}).get("next")
            page = self.get(following) if following else None
        return items


# --- Small helpers ----------------------------------------------------------------------------

def attributes(item):
    return (item or {}).get("attributes") or {}


def related_id(item, name):
    return ((((item or {}).get("relationships") or {}).get(name) or {}).get("data") or {}).get("id")


def included(payload, kind):
    """{id: attributes} of the resources of a kind that came along with an answer."""
    return {item["id"]: attributes(item) for item in (payload or {}).get("included") or [] if item.get("type") == kind}


def lower(state):
    return (state or "unknown").lower().replace("_", " ")


def names(items):
    return ", ".join(sorted(attributes(item).get("name", "?") for item in items))


def split_names(text):
    return [name.strip() for name in (text or "").split(",") if name.strip()]


def github_output(key, value):
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        delimiter = f"TEXT_{secrets.token_hex(8)}"
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(f"{key}<<{delimiter}\n{value}\n{delimiter}\n" if "\n" in str(value) else f"{key}={value}\n")


def summary(lines):
    print("\n".join(lines), flush=True)
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n\n")


def warn(message):
    print(f"::warning::{message}", flush=True)


def find_app(client, bundle_id):
    # Compared again: nothing says that the filter only finds exact matches.
    for app in client.get_all("/v1/apps", {"filter[bundleId]": bundle_id}):
        if attributes(app).get("bundleId") == bundle_id:
            print(f"App Store Connect: {attributes(app).get('name', '?')} ({bundle_id}).", flush=True)
            return app["id"]
    raise ApiError(f"App Store Connect has no app {bundle_id} for this key.")


# --- Versions and notes -----------------------------------------------------------------------

def git(*arguments):
    result = subprocess.run(["git", *arguments], capture_output=True, text=True)
    if result.returncode != 0:
        raise ApiError(f"git {arguments[0]} failed: {result.stderr.strip()}")
    return result.stdout


def version_key(text):
    """(1, 2, 0) for 1.2; None for anything but one to three dotted numbers."""
    if not re.fullmatch(r"\d+(\.\d+){0,2}", str(text or "")):
        return None
    numbers = [int(part) for part in text.split(".")]
    return tuple(numbers + [0] * (3 - len(numbers)))


def last_release_tag():
    """The highest release tag, v1.6 or v1.6.1, or ''."""
    tags = [tag for tag in git("tag", "--list", "v*").split() if re.fullmatch(r"v\d+\.\d+(\.\d+)?", tag)]
    return max(tags, key=lambda tag: version_key(tag[1:]), default="")


def next_version(latest, bump, three_parts):
    """The version after the latest one, or the first: 1.6 → 1.7 (minor), 1.6.1 (patch) or 2.0
    (major). Only a patch has a third number, unless every version of the app has three."""
    if latest:
        major, minor, patch = version_key(latest)
        version = {"major": (major + 1, 0, 0), "minor": (major, minor + 1, 0), "patch": (major, minor, patch + 1)}[bump]
    else:
        version = (1, 0, 0)
    return ".".join(str(number) for number in version[:3 if three_parts or version[2] else 2])


def store_versions(client, app, platform=None):
    return client.get_all(f"/v1/apps/{app}/appStoreVersions", {"filter[platform]": platform} if platform else None)


def version_state(version):
    found = attributes(version)
    return found.get("appVersionState") or found.get("appStoreState") or ""


def approved_version(versions):
    """The highest version Apple approved, on any platform, or ''."""
    approved = [attributes(version).get("versionString") for version in versions
                if version_state(version) in CLOSED_STATES]
    return max((version for version in approved if version_key(version)), key=version_key, default="")


def changes_since(tag):
    """What the commits since a tag say, without merges, dependency bumps or what a release commits
    by itself."""
    subjects = git("log", "--no-merges", "--format=%s", *([f"{tag}..HEAD"] if tag else ["-n", "40"])).splitlines()
    kept = [f"- {subject}" for subject in subjects if not subject.startswith(("Publish v", "Bump "))]
    return "\n".join(kept[:80]) or f"- No notable change since {tag or 'the start'}."


def release_notes(text, previous, tag):
    """The GitHub release's: what its owner wrote, then the commits."""
    if not previous:
        return text or "First release."
    parts = [text, "### Changes", changes_since(previous),
             f"**Full Changelog**: https://github.com/{os.environ['GITHUB_REPOSITORY']}/compare/{previous}...{tag}"]
    return "\n\n".join(part for part in parts if part)


def trim_what_to_test(text):
    """What to Test as TestFlight takes it: at most 4000 characters, cut at a line."""
    text = (text or "").strip()
    if len(text) <= WHAT_TO_TEST_LIMIT:
        return text
    cut = text[:WHAT_TO_TEST_LIMIT - 2]
    if "\n" in cut:
        cut = cut[:cut.rindex("\n")]
    return cut.rstrip() + "\n…"


# --- TestFlight -------------------------------------------------------------------------------

def choose_groups(groups, wanted, internal):
    """The TestFlight groups builds go to: those named, else every internal group, else the app's
    only external one."""
    kind = "internal" if internal else "external"
    found = [group for group in groups if bool(attributes(group).get("isInternalGroup")) == internal]
    if not found:
        raise ApiError(f"The app has no {kind} TestFlight group: create one in App Store Connect → TestFlight and "
                       "add its testers.")
    if wanted:
        by_name = {attributes(group).get("name"): group for group in found}
        missing = [name for name in wanted if name not in by_name]
        if missing:
            raise ApiError(f"No {kind} TestFlight group is named {', '.join(missing)}; the {kind} groups are: "
                           f"{names(found)}.")
        return [by_name[name] for name in wanted]
    if not internal and len(found) > 1:
        raise ApiError(f"The app has several external TestFlight groups ({names(found)}): name those to use, "
                       "separated by commas, in the variable the workflow passes as external_groups.")
    return found


def testers_problems(client, app, arguments):
    """(groups, problems): the groups the builds go to, and what keeps them from getting any."""
    groups = client.get_all("/v1/betaGroups", {"filter[app]": app})
    chosen, problems = [], []
    kinds = [("Internal", arguments.internal_groups)]
    if arguments.testers == "external":
        kinds.append(("External", arguments.external_groups))
        problems += missing_test_information(client, app)
    for kind, wanted in kinds:
        try:
            found = choose_groups(groups, split_names(wanted), kind == "Internal")
        except ApiError as error:
            problems.append(str(error))
        else:
            print(f"{kind} testers: {names(found)}.", flush=True)
            chosen += found
    return chosen, problems


def missing_test_information(client, app):
    """What App Store Connect → TestFlight → Test Information lacks for Beta App Review."""
    problems = []
    localizations = client.get_all("/v1/betaAppLocalizations", {"filter[app]": app})
    if not any(attributes(item).get("description") and attributes(item).get("feedbackEmail") for item in localizations):
        problems.append("TestFlight → Test Information needs a Beta App Description and a Feedback Email before "
                        "external testers can get a build.")
    contact = attributes((client.get(f"/v1/apps/{app}/betaAppReviewDetail") or {}).get("data"))
    if not all(contact.get(key) for key in ("contactFirstName", "contactLastName", "contactPhone", "contactEmail")):
        problems.append("TestFlight → Test Information needs the Beta App Review contact (name, phone, email).")
    return problems


def find_build(client, app, platform, version, number):
    """The build of this platform, version and number, or None."""
    payload = client.get("/v1/builds", {
        "filter[app]": app,
        "filter[version]": str(number),
        "filter[preReleaseVersion.platform]": platform,
        "filter[preReleaseVersion.version]": version,
        "limit": 1,
    }) or {}
    return next(iter(payload.get("data") or []), None)


def wait_for_build(client, app, platform, version, number, deadline):
    label = f"{PLATFORM_NAMES[platform]} {version} ({number})"
    reported = None
    while True:
        build = find_build(client, app, platform, version, number)
        state = attributes(build).get("processingState") if build else "NOT_LISTED_YET"
        if state == "VALID":
            return build
        if state in BUILD_REJECTED:
            raise ApiError(f"App Store Connect rejected {label}: {lower(state)}. It emailed the reason to the account.")
        if state != reported:
            print(f"{label}: {lower(state)}.", flush=True)
            reported = state
        if time.time() >= deadline:
            raise ApiError(f"{label} was still {lower(state)} after the time allowed; re-run this job to wait again.")
        time.sleep(30)


def newest_build(client, app, platform):
    """(build, version) of the newest build TestFlight can still hand out, or None."""
    payload = client.get("/v1/builds", {
        "filter[app]": app,
        "filter[preReleaseVersion.platform]": platform,
        "filter[processingState]": "VALID",
        "filter[expired]": "false",
        "sort": "-uploadedDate",
        "include": "preReleaseVersion",
        "limit": 1,
    }) or {}
    for build in payload.get("data") or []:
        train = included(payload, "preReleaseVersions").get(related_id(build, "preReleaseVersion")) or {}
        return build, train.get("version", "?")
    return None


def set_what_to_test(client, app, build_id, text):
    locales = sorted({
        attributes(item).get("locale") for item in client.get_all("/v1/betaAppLocalizations", {"filter[app]": app})
        if attributes(item).get("locale")
    }) or ["en-US"]
    existing = {attributes(item).get("locale"): item["id"]
                for item in client.get_all(f"/v1/builds/{build_id}/betaBuildLocalizations")}
    for locale in locales:
        if locale in existing:
            client.request("PATCH", f"/v1/betaBuildLocalizations/{existing[locale]}", body={"data": {
                "type": "betaBuildLocalizations", "id": existing[locale], "attributes": {"whatsNew": text}}})
        else:
            client.request("POST", "/v1/betaBuildLocalizations", body={"data": {
                "type": "betaBuildLocalizations",
                "attributes": {"locale": locale, "whatsNew": text},
                "relationships": {"build": {"data": {"type": "builds", "id": build_id}}},
            }})
    return locales


def add_to_groups(client, build_id, groups):
    def holding():
        return {group["id"] for group in client.get_all("/v1/betaGroups", {"filter[builds]": build_id})}

    before = holding()
    lines = []
    for group in groups:
        name = attributes(group).get("name", "?")
        if attributes(group).get("isInternalGroup") and attributes(group).get("hasAccessToAllBuilds"):
            lines.append(f"{name}: gets every build by itself")
        elif group["id"] in before:
            lines.append(f"{name}: already has it")
        else:
            try:
                client.request("POST", f"/v1/builds/{build_id}/relationships/betaGroups",
                               body={"data": [{"type": "betaGroups", "id": group["id"]}]})
            except ApiError as error:
                # A conflict is only harmless when the group has the build after all.
                if error.status != 409 or group["id"] not in holding():
                    raise
            lines.append(f"{name}: added")
    return lines


def submit_beta_review(client, build_id):
    """Asks Beta App Review for the build, unless it already was; returns the review's state."""
    def submission():
        return (client.get(f"/v1/builds/{build_id}/betaAppReviewSubmission") or {}).get("data")

    found = submission()
    if not found:
        try:
            found = client.request("POST", "/v1/betaAppReviewSubmissions", body={"data": {
                "type": "betaAppReviewSubmissions",
                "relationships": {"build": {"data": {"type": "builds", "id": build_id}}},
            }}).get("data")
        except ApiError as error:
            found = submission() if error.status == 409 else None
            if not found:
                raise
    return lower(attributes(found).get("betaReviewState") or "WAITING_FOR_REVIEW")


# --- App Store and notarization versions ------------------------------------------------------

def create_store_version(client, app, platform, version, review_type=None):
    found = {"platform": platform, "versionString": version}
    if review_type:
        found["reviewType"] = review_type
    return client.request("POST", "/v1/appStoreVersions", body={"data": {
        "type": "appStoreVersions",
        "attributes": found,
        "relationships": {"app": {"data": {"type": "apps", "id": app}}},
    }})["data"]


def prepare_store_version(client, app, platform, version, build_id, store):
    """Gives the platform's version to submit this number and this build, creating it if need be;
    nothing is submitted."""
    versions = store_versions(client, app, platform)
    editable = [item for item in versions if version_state(item) in EDITABLE_STATES]
    held = [item for item in versions if version_state(item) in REVIEW_STATES]
    if editable:
        target = editable[0]
        previous = attributes(target).get("versionString")
        if previous != version:
            client.request("PATCH", f"/v1/appStoreVersions/{target['id']}", body={"data": {
                "type": "appStoreVersions", "id": target["id"], "attributes": {"versionString": version}}})
            outcome = f"version {previous} renamed {version}"
        else:
            outcome = f"version {version} reused"
    elif held:
        raise ApiError(f"{PLATFORM_NAMES[platform]} {attributes(held[0]).get('versionString')} is with Apple "
                       f"({lower(version_state(held[0]))}): once Apple answers, or once you remove it from review "
                       "in App Store Connect, re-run this job.")
    else:
        target = create_store_version(client, app, platform, version,
                                      "NOTARIZATION" if store == "notarization" else None)
        outcome = f"version {version} created"
    client.request("PATCH", f"/v1/appStoreVersions/{target['id']}/relationships/build",
                   body={"data": {"type": "builds", "id": build_id}})
    return outcome


# --- Xcode Cloud ------------------------------------------------------------------------------

def xcode_cloud_product(client, app):
    product = client.get(f"/v1/apps/{app}/ciProduct")
    if not product or not product.get("data"):
        raise ApiError("Xcode Cloud is not set up for this app: in Xcode, open the Report navigator, choose Cloud and "
                       f"create the workflow {SETUP} describes.")
    return product["data"]["id"]


def starts_on_tag(workflow, tag):
    """Whether pushing this tag starts the workflow."""
    source = (attributes(workflow).get("tagStartCondition") or {}).get("source") or {}
    if source.get("isAllMatch"):
        return True
    for item in source.get("patterns") or []:
        pattern = item.get("pattern") or ""
        if tag.startswith(pattern) if item.get("isPrefix") else tag == pattern:
            return True
    return False


def archive_platform(action):
    """IOS or MAC_OS for an archive action of an Xcode Cloud workflow, else None."""
    if action.get("actionType") != "ARCHIVE":
        return None
    return ARCHIVE_PLATFORMS.get(action.get("platform")) or ARCHIVE_DESTINATIONS.get(action.get("destination"))


def starts_by_itself(workflow):
    """Whether anything but GitHub's ci/ tags starts the workflow."""
    return starts_on_tag(workflow, RELEASE_TAG_SAMPLE) or any(
        attributes(workflow).get(f"{start}StartCondition") for start in ("branch", "pullRequest", "scheduled"))


def cloud_workflow_problems(client, product, platforms):
    """What keeps Xcode Cloud from building the app when GitHub asks for it."""
    enabled = [workflow for workflow in client.get_all(f"/v1/ciProducts/{product}/workflows")
               if attributes(workflow).get("isEnabled", True)]
    wasteful = [workflow for workflow in enabled if starts_by_itself(workflow)]
    if wasteful:
        warn(f"Xcode Cloud also starts by itself, on branches, pull requests, other tags or a schedule "
             f"({names(wasteful)}): those builds spend the included compute hours too.")
    workflows = [workflow for workflow in enabled if starts_on_tag(workflow, CLOUD_TAG_SAMPLE)]
    if not workflows:
        return ["No enabled Xcode Cloud workflow starts on tags beginning with ci/: give one a Tag Changes start "
                f"condition for custom tags beginning with ci/ ({SETUP})."]
    if len(workflows) > 1:
        return [f"Several Xcode Cloud workflows start on ci/ tags ({names(workflows)}): keep one, or every build runs "
                "twice."]
    found = attributes(workflows[0])
    name = found.get("name", "?")
    print(f"Xcode Cloud workflow: {name}.", flush=True)
    problems = []
    for platform in platforms:
        archives = [action for action in found.get("actions") or [] if archive_platform(action) == platform]
        if not archives:
            problems.append(f"The Xcode Cloud workflow {name} has no Archive - {PLATFORM_NAMES[platform]} action.")
        elif not any(action.get("buildDistributionAudience") == "APP_STORE_ELIGIBLE" for action in archives):
            problems.append(f"The Archive - {PLATFORM_NAMES[platform]} action of the Xcode Cloud workflow {name} must "
                            "prepare the build for TestFlight and App Store.")
    return problems


def build_number_note(client, app, product, version, platforms):
    """A warning when App Store Connect would refuse Xcode Cloud's next build number, or None. An
    iOS number must be above those of the same version, a Mac one above every number before it."""
    runs = (client.get(f"/v1/ciProducts/{product}/buildRuns",
                       {"sort": "-number", "limit": 1, "fields[ciBuildRuns]": "number"}) or {}).get("data") or []
    upcoming = int(attributes(runs[0]).get("number") or 0) + 1 if runs else 1
    highest, holder = 0, ""
    for platform in platforms:
        query = {"filter[app]": app, "filter[preReleaseVersion.platform]": platform, "fields[builds]": "version"}
        if platform == "IOS":
            query["filter[preReleaseVersion.version]"] = version
        for build in client.get_all("/v1/builds", query):
            number = str(attributes(build).get("version", ""))
            if number.isdigit() and int(number) > highest:
                highest, holder = int(number), PLATFORM_NAMES[platform]
    if upcoming > highest:
        return None
    return (f"Xcode Cloud numbers its next build {upcoming}, unless you raised it, but App Store Connect already has "
            f"{holder} build {highest} and would refuse it: in App Store Connect → Xcode Cloud → Settings → "
            f"Build Number, make the next one at least {highest + 1}.")


def reference_name(payload, run):
    """The tag (or branch) an Xcode Cloud build was made from."""
    reference = included(payload, "scmGitReferences").get(related_id(run, "sourceBranchOrTag")) or {}
    canonical = reference.get("canonicalName") or ""
    return canonical[len("refs/tags/"):] if canonical.startswith("refs/tags/") else reference.get("name", "")


def find_cloud_run(client, product, tag, timeout):
    """The Xcode Cloud build the tag started, once Xcode Cloud lists it."""
    deadline = time.time() + timeout
    while True:
        payload = client.get(f"/v1/ciProducts/{product}/buildRuns",
                             {"sort": "-number", "limit": 20, "include": "sourceBranchOrTag"}) or {}
        for run in payload.get("data") or []:
            if reference_name(payload, run) == tag:
                return run
        if time.time() >= deadline:
            raise ApiError(f"Xcode Cloud started no build for {tag} within {timeout // 60} minutes. It happens: "
                           "re-run this job. If it happens again, see in App Store Connect → Xcode Cloud whether "
                           "the app still has its workflow, its access to the repository and compute hours left.")
        time.sleep(15)


def wait_for_cloud_run(client, run_id, timeout):
    deadline = time.time() + timeout
    reported = None
    while True:
        run = client.get(f"/v1/ciBuildRuns/{run_id}")["data"]
        progress = attributes(run).get("executionProgress", "PENDING")
        if progress == "COMPLETE":
            return run
        if progress != reported:
            print(f"Xcode Cloud build {attributes(run).get('number', '?')}: {lower(progress)}.", flush=True)
            reported = progress
        if time.time() >= deadline:
            raise ApiError(f"Xcode Cloud build {attributes(run).get('number', '?')} was still {lower(progress)} "
                           f"after {timeout // 60} minutes.")
        time.sleep(60)


def archive_actions(client, run_id):
    return [action for action in client.get_all(f"/v1/ciBuildRuns/{run_id}/actions")
            if attributes(action).get("actionType") == "ARCHIVE"]


def failure(client, action):
    """An archive that failed, with the errors Xcode Cloud reports."""
    issues = [attributes(issue) for issue in client.get_all(f"/v1/ciBuildActions/{action['id']}/issues")]
    errors = dict.fromkeys((issue.get("message") or "?").rstrip(". ") for issue in issues
                           if issue.get("issueType") == "ERROR")
    found = f"{attributes(action).get('name', 'Archive')} {lower(attributes(action).get('completionStatus'))}"
    return f"{found}: {' / '.join(list(errors)[:5])}" if errors else found


def uploaded_builds(client, run_id, platforms, timeout=600):
    """{platform: (build number, version)} of what an Xcode Cloud build uploaded, waiting a while for
    the platforms still missing."""
    deadline = time.time() + timeout
    while True:
        # The run's list only serves to name its builds: asked there to include their version too,
        # App Store Connect hands them back stripped of every attribute. /v1/builds tells the rest.
        listed = client.get_all(f"/v1/ciBuildRuns/{run_id}/builds")
        payload = {}
        if listed:
            payload = client.get("/v1/builds", {"filter[id]": ",".join(build["id"] for build in listed),
                                                "include": "preReleaseVersion", "limit": 200}) or {}
        trains = included(payload, "preReleaseVersions")
        builds = {}
        for build in payload.get("data") or []:
            train = trains.get(related_id(build, "preReleaseVersion")) or {}
            builds[train.get("platform")] = (str(attributes(build).get("version", "")), train.get("version", ""))
        if all(platform in builds for platform in platforms) or time.time() >= deadline:
            return builds
        time.sleep(30)


# --- Xcode Cloud's files ----------------------------------------------------------------------

def is_ad_hoc(file_name):
    """Whether an export is the Ad Hoc one, which Xcode 15 renamed Release Testing."""
    letters = re.sub(r"[^a-z]", "", file_name.lower())
    return "adhoc" in letters or "releasetesting" in letters


def download(client, artifact, path):
    url = attributes(artifact).get("downloadUrl") or attributes(
        (client.get(f"/v1/ciArtifacts/{artifact['id']}") or {}).get("data")).get("downloadUrl")
    name = attributes(artifact).get("fileName", "a file")
    if not url:
        raise ApiError(f"Xcode Cloud gives no download link for {name}.")
    for attempt in range(4):
        try:
            with urllib.request.urlopen(url, timeout=300) as response, open(path, "wb") as handle:
                shutil.copyfileobj(response, handle, 1024 * 1024)
            return
        except (OSError, http.client.HTTPException) as error:
            if attempt == 3:
                raise ApiError(f"Could not download {name}: {error}") from None
            time.sleep(10 * (attempt + 1))


def save_ipa(path, file_name, directory):
    """Writes ios-adhoc.ipa: the IPA is the file itself, or sits in the export folder Xcode Cloud
    zipped. Returns what it wrote, or None when there is no IPA."""
    destination = os.path.join(directory, "ios-adhoc.ipa")
    if not zipfile.is_zipfile(path):
        return None
    with zipfile.ZipFile(path) as archive:
        entries = archive.namelist()
        if any(name.startswith("Payload/") for name in entries):
            shutil.copyfile(path, destination)
            return destination
        ipas = [name for name in entries if name.endswith(".ipa")]
        if not ipas:
            return None
        with archive.open(ipas[0]) as source, open(destination, "wb") as target:
            shutil.copyfileobj(source, target)
    return destination


def save_mac_app(path, file_name, directory):
    """Writes macos.zip, which holds the Mac app alone, its symbolic links kept; anything but a zip
    keeps its own extension. Returns what it wrote."""
    if not zipfile.is_zipfile(path):
        destination = os.path.join(directory, "macos" + (os.path.splitext(file_name)[1].lower() or ".bin"))
        shutil.copyfile(path, destination)
        return destination
    destination = os.path.join(directory, "macos.zip")
    with zipfile.ZipFile(path) as archive:
        roots = {name[:name.index(".app/") + len(".app")] for name in archive.namelist() if ".app/" in name}
    root = min(roots, key=len, default="")
    if "/" not in root:
        shutil.copyfile(path, destination)
        return destination
    # Python's zipfile would turn the app's symbolic links into files.
    with tempfile.TemporaryDirectory() as work:
        subprocess.run(["unzip", "-q", path, root + "/*", "-d", work], check=True)
        folder, app = os.path.split(os.path.join(work, root))
        subprocess.run(["zip", "-qry", os.path.abspath(destination), app], cwd=folder, check=True)
    return destination


# --- Commands ---------------------------------------------------------------------------------

def command_prepare(client, arguments):
    if arguments.release and os.environ.get("GITHUB_REF") != "refs/heads/main":
        raise ApiError("Releases are made from main: start this workflow from main.")
    previous = last_release_tag()
    # The commits a release makes by itself, "Publish v1.6 …", don't call for a new one.
    if arguments.release and previous and all(
            subject.startswith("Publish v") for subject in git("log", "--format=%s", f"{previous}..HEAD").splitlines()):
        raise ApiError(f"Nothing changed on main since {previous}.")

    app = find_app(client, arguments.bundle_id)
    product = xcode_cloud_product(client, app)
    problems = cloud_workflow_problems(client, product, arguments.platforms)
    problems += testers_problems(client, app, arguments)[1]
    versions = store_versions(client, app)
    if arguments.store:
        problems += [
            f"{PLATFORM_NAMES[found['platform']]} {found.get('versionString', '?')} is with Apple "
            f"({lower(version_state(version))}): wait for its answer, or remove it from review in App Store Connect."
            for version in versions for found in [attributes(version)]
            if found.get("platform") in arguments.platforms and version_state(version) in REVIEW_STATES]
    if problems:
        raise ApiError(" ".join(problems))

    # Apple takes no new build of a version it approved, tagged or not.
    latest = max(previous[1:], approved_version(versions), key=lambda version: version_key(version) or (0, 0, 0))
    version = next_version(latest, arguments.bump, arguments.three_part_version)
    tag = f"v{version}"
    note = build_number_note(client, app, product, version, arguments.platforms)
    if note:
        warn(note)
    # App Store Connect takes no Mac build before the app has its macOS platform.
    if "MAC_OS" in arguments.platforms and not any(attributes(item).get("platform") == "MAC_OS" for item in versions):
        create_store_version(client, app, "MAC_OS", version)
        print(f"Added the macOS platform to the app, as version {version}; nothing is submitted.")

    text = arguments.notes.strip()
    if arguments.release:
        notes = release_notes(text, previous, tag)
        what_to_test = "\n\n".join(part for part in (text, changes_since(previous)) if part)
    else:
        notes = ""
        what_to_test = text or changes_since(previous)
    for key, value in (("version", version), ("tag", tag), ("notes", notes), ("what_to_test", what_to_test)):
        github_output(key, value)
    summary([f"### {'Release' if arguments.release else 'TestFlight'} {version}", "",
             f"Follows {latest}." if latest else "The first version.", "", notes or what_to_test])


def command_cloud_build(client, arguments):
    product = xcode_cloud_product(client, find_app(client, arguments.bundle_id))
    run = find_cloud_run(client, product, arguments.tag, arguments.start_timeout)
    number = attributes(run).get("number", "?")
    print(f"Xcode Cloud build {number} builds {arguments.tag}.", flush=True)
    run = wait_for_cloud_run(client, run["id"], arguments.timeout)
    status = attributes(run).get("completionStatus")
    archives = archive_actions(client, run["id"])
    failed = [failure(client, action) for action in archives
              if attributes(action).get("completionStatus") != "SUCCEEDED"]
    if failed or not archives:
        raise ApiError(f"Xcode Cloud build {number} {lower(status)}. {'; '.join(failed) or 'No archive'}. Its logs are "
                       "in App Store Connect → Xcode Cloud → Builds; re-running this job starts another build.")
    if status != "SUCCEEDED":
        warn(f"Xcode Cloud build {number} {lower(status)} after archiving: a post-action failed; see App Store Connect "
             "→ Xcode Cloud → Builds.")
    builds = uploaded_builds(client, run["id"], arguments.platforms)
    lines = [f"### Xcode Cloud build {number}", ""]
    for platform in arguments.platforms:
        name = PLATFORM_NAMES[platform]
        if platform not in builds:
            raise ApiError(f"Xcode Cloud build {number} uploaded no {name} build to App Store Connect.")
        build, version = builds[platform]
        if version != arguments.version:
            raise ApiError(f"Xcode Cloud built {name} {version}, not {arguments.version}: is ci_post_clone.sh in this "
                           "commit, executable, in a ci_scripts folder next to the Xcode project?")
        lines.append(f"- {name} {version} ({build}) uploaded to App Store Connect")
        github_output("ios_build" if platform == "IOS" else "mac_build", build)
    github_output("run_id", run["id"])
    summary(lines)


def command_files(client, arguments):
    deadline = time.time() + arguments.timeout
    while True:
        # A Mac archive has exports too: the iOS action's come first.
        actions = sorted(archive_actions(client, arguments.run_id),
                         key=lambda action: "ios" not in attributes(action).get("name", "").lower())
        found = [artifact for action in actions for artifact in
                 client.get_all(f"/v1/ciBuildActions/{action['id']}/artifacts")]
        wanted = [(save_ipa, "no Ad Hoc IPA: it makes one only when the developer account has a registered device "
                             "(developer.apple.com → Devices)",
                   [artifact for artifact in found if attributes(artifact).get("fileType") == "ARCHIVE_EXPORT"
                    and is_ad_hoc(attributes(artifact).get("fileName", ""))])]
        if "MAC_OS" in arguments.platforms:
            wanted.append((save_mac_app, "no notarized Mac app: its workflow needs a Notarize post-action for the "
                                         "macOS archive",
                           [artifact for artifact in found
                            if attributes(artifact).get("fileType") == "STAPLED_NOTARIZED_ARCHIVE"]))
        if all(artifacts for _, _, artifacts in wanted) or time.time() >= deadline:
            break
        print("Waiting for Xcode Cloud to list its files.", flush=True)
        time.sleep(60)
    print("Xcode Cloud's files: " + (", ".join(
        f"{attributes(artifact).get('fileName', '?')} ({attributes(artifact).get('fileType', '?')})"
        for artifact in found) or "none") + ".", flush=True)

    os.makedirs(arguments.directory, exist_ok=True)
    missing = []
    for save, reason, artifacts in wanted:
        for artifact in artifacts:
            with tempfile.TemporaryDirectory() as work:
                raw = os.path.join(work, "download")
                download(client, artifact, raw)
                written = save(raw, attributes(artifact).get("fileName", ""), arguments.directory)
            if written:
                print(f"Wrote {written} ({os.path.getsize(written) // 1024} KiB).", flush=True)
                break
        else:
            missing.append(reason)
    if missing:
        raise ApiError(f"Xcode Cloud made {'; and '.join(missing)}.")


def command_distribute(client, arguments):
    app = find_app(client, arguments.bundle_id)
    groups, problems = testers_problems(client, app, arguments)
    if problems:
        raise ApiError(" ".join(problems))
    numbers = {"IOS": arguments.ios_build, "MAC_OS": arguments.mac_build}
    platforms = arguments.platforms if arguments.latest else [platform for platform in numbers if numbers[platform]]
    if not platforms or not (arguments.latest or arguments.version):
        raise ApiError("distribute needs --version with --ios-build or --mac-build, or --latest.")
    deadline = time.time() + arguments.timeout
    failed = []
    for platform in platforms:
        # One platform's trouble doesn't hold the other back; a re-run finds what is already done.
        try:
            distribute(client, app, platform, numbers[platform], groups, arguments, deadline)
        except ApiError as error:
            failed.append(str(error))
    if failed:
        raise ApiError(" ".join(failed))


def distribute(client, app, platform, number, groups, arguments, deadline):
    name = PLATFORM_NAMES[platform]
    if arguments.latest:
        found = newest_build(client, app, platform)
        if not found:
            print(f"::notice::TestFlight has no {name} build it can hand out yet.", flush=True)
            return
        build, version = found
    else:
        version = arguments.version
        build = wait_for_build(client, app, platform, version, number, deadline)
    lines = [f"### {name} {version} ({attributes(build).get('version', number)})", ""]
    text = trim_what_to_test(arguments.what_to_test)
    if text:
        lines.append(f"- What to Test: written in {', '.join(set_what_to_test(client, app, build['id'], text))}")
    lines += [f"- TestFlight group {line}" for line in add_to_groups(client, build["id"], groups)]
    if arguments.testers == "external":
        lines.append(f"- Beta App Review: {submit_beta_review(client, build['id'])}")
    if arguments.store:
        outcome = prepare_store_version(client, app, platform, version, build["id"], arguments.store)
        lines.append(f"- {'Notarization' if arguments.store == 'notarization' else 'App Store'}: {outcome}, with this "
                     f"build. In App Store Connect, write What's New for {name} and submit it.")
    summary(lines)


def command_accepted(client, arguments):
    app = find_app(client, arguments.bundle_id)
    query = {
        "filter[platform]": "IOS",
        "include": "alternativeDistributionPackage",
        "fields[appStoreVersions]": "versionString,appVersionState,createdDate,alternativeDistributionPackage",
    }
    if arguments.version:
        query["filter[versionString]"] = arguments.version
    found = []
    for version in client.get_all(f"/v1/apps/{app}/appStoreVersions", query):
        about = attributes(version)
        package = related_id(version, "alternativeDistributionPackage")
        if not package:
            # Not every answer carries the linkage: ask for it.
            linked = client.get(f"/v1/appStoreVersions/{version['id']}/alternativeDistributionPackage")
            package = ((linked or {}).get("data") or {}).get("id")
        if package:
            found.append((about.get("createdDate") or "", about.get("versionString") or "", package))
    if not found:
        print("Apple has accepted no version for alternative distribution yet.")
        return
    _, version, package = max(found)
    print(f"Apple accepted {version} for alternative distribution, as package {package}.")
    github_output("version", version)
    github_output("adp_id", package)


def switch(text):
    """--mac as well as --mac true and --mac false: a workflow passes its boolean inputs as they are."""
    if text.lower() not in ("true", "false", ""):
        raise argparse.ArgumentTypeError("expected true or false")
    return text.lower() == "true"


def parse(argv):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
                                     allow_abbrev=False)
    commands = parser.add_subparsers(dest="command", required=True)

    def command(name, run, text):
        found = commands.add_parser(name, help=text, allow_abbrev=False)
        found.set_defaults(run=run)
        return found

    def flag(command, name, text):
        command.add_argument(name, type=switch, nargs="?", const=True, default=False, metavar="true|false", help=text)

    def testers(command):
        command.add_argument("--testers", choices=("internal", "external"), default="internal",
                             help="External ones get the build too, once Beta App Review approves it.")
        command.add_argument("--internal-groups", default="", help="Comma-separated; by default, all of them.")
        command.add_argument("--external-groups", default="", help="Comma-separated; by default, the only one.")
        command.add_argument("--store", choices=("", "app-store", "notarization"), default="",
                             help="Also prepare the version to submit.")

    prepare = command("prepare", command_prepare, "Check the setup, choose the version and write the notes.")
    prepare.add_argument("--bundle-id", required=True)
    flag(prepare, "--mac", "Xcode Cloud builds the Mac app too.")
    flag(prepare, "--release", "The version gets released, from main, rather than tested.")
    prepare.add_argument("--bump", choices=("patch", "minor", "major"), default="minor")
    flag(prepare, "--three-part-version", "Always 1.7.0, never 1.7.")
    prepare.add_argument("--notes", default="", help="What's new: before a release's commits, instead of a test's.")
    testers(prepare)

    build = command("cloud-build", command_cloud_build, "Wait for the Xcode Cloud build a ci/ tag started.")
    build.add_argument("--bundle-id", required=True)
    flag(build, "--mac", "Wait for its Mac build too.")
    build.add_argument("--tag", required=True, help="The tag that started it, such as ci/v1.6/123-1.")
    build.add_argument("--version", required=True, help="The version the tag names; the builds must carry it.")
    build.add_argument("--start-timeout", type=int, default=900)
    build.add_argument("--timeout", type=int, default=7200)

    files = command("files", command_files, "Download an Xcode Cloud build's Ad Hoc IPA and notarized Mac app.")
    flag(files, "--mac", "Download the notarized Mac app too.")
    files.add_argument("--run-id", required=True, help="The Xcode Cloud build's id, as cloud-build wrote it.")
    files.add_argument("--directory", required=True)
    files.add_argument("--timeout", type=int, default=900)

    hand_out = command("distribute", command_distribute, "Hand builds to the testers and to the versions to submit.")
    hand_out.add_argument("--bundle-id", required=True)
    hand_out.add_argument("--version", default="")
    hand_out.add_argument("--ios-build", default="")
    hand_out.add_argument("--mac-build", default="")
    flag(hand_out, "--latest", "Take the newest builds TestFlight has.")
    flag(hand_out, "--mac", "With --latest, the newest Mac build too.")
    hand_out.add_argument("--what-to-test", default="")
    testers(hand_out)
    hand_out.add_argument("--timeout", type=int, default=3600)

    accepted = command("accepted", command_accepted, "Find the newest version accepted for alternative distribution.")
    accepted.add_argument("--bundle-id", required=True)
    accepted.add_argument("--version", default="", help="This one rather than the newest.")

    arguments = parser.parse_args(argv)
    arguments.platforms = ["IOS", "MAC_OS"] if getattr(arguments, "mac", False) else ["IOS"]
    return arguments


def main(argv=None):
    arguments = parse(argv)
    try:
        arguments.run(Client(), arguments)
    except ApiError as error:
        problem = " ".join(str(error).split())
        if os.environ.get("GITHUB_ACTIONS"):
            print(f"::error::{problem}")
        else:
            print(f"appstore.py: {problem}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
