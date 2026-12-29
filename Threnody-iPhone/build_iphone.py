"""Check the Threnody Xcode project, build a signed device app and split the IPA."""
import argparse
from datetime import datetime
import hashlib
import json
from pathlib import Path
import plistlib
import re
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as xml
from zipfile import ZipFile

from parts import check, split

ROOT = Path(__file__).resolve().parent
NAME = "Threnody"
PROJECT = ROOT / (NAME + ".xcodeproj")


def sha(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for buf in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(buf)
    return digest.hexdigest()


def preflight():
    config = (PROJECT / "project.pbxproj").read_text(encoding="utf-8")
    scheme = xml.parse(PROJECT / "xcshareddata/xcschemes/Threnody.xcscheme")
    targets = re.findall(r'([A-F0-9]{24}) /\* Threnody \*/ = \{\s*isa = PBXNativeTarget;', config)
    check(len(targets) == 1, "Missing native target")
    refs = scheme.findall(".//BuildableReference")
    check(refs and all(r.get("BlueprintIdentifier") == targets[0] for r in refs),
          "Xcode scheme target mismatch")
    check('Threnody.pck in Resources' in config and 'SDKROOT = iphoneos' in config,
          "Missing game pack or wrong SDK")
    for name in (NAME, "MoltenVK"):
        folder = ROOT / (name + ".xcframework")
        libs = plistlib.loads((folder / "Info.plist").read_bytes())["AvailableLibraries"]
        check(any(d["LibraryIdentifier"] == "ios-arm64" and "arm64" in d["SupportedArchitectures"]
                  for d in libs), f"Missing arm64 library for {name}")
        for d in libs:
            lib = folder / d["LibraryIdentifier"] / d["LibraryPath"]
            check(lib.stat().st_size > 0, f"Empty library {lib.name}")
    for suffix in ("plist", "xcprivacy", "entitlements"):
        for p in (ROOT / NAME).rglob("*." + suffix):
            plistlib.loads(p.read_bytes())
    plistlib.loads((ROOT / "PrivacyInfo.xcprivacy").read_bytes())
    for path in (ROOT / NAME).rglob("Contents.json"):
        for item in json.loads(path.read_text()).get("images", ()):
            if "filename" in item:
                check((path.parent / item["filename"]).is_file(), "Missing " + item["filename"])
    for row in (ROOT / "Resources.sha256").read_text().splitlines():
        digest, path = row.split("  ", 1)
        check(sha(ROOT / path) == digest, "Resource checksum mismatch for " + path)
    print("Verified iPhone resources, app target and scheme.")


def validate_app(app):
    subprocess.run(["codesign", "--verify", "--deep", "--strict", str(app)], check=True)
    info = plistlib.loads((app / "Info.plist").read_bytes())
    check("iPhoneOS" in info["CFBundleSupportedPlatforms"], "A device build is required")
    check((app / info["CFBundleExecutable"]).is_file(), "Missing device executable")
    check(sha(app / "Threnody.pck") == sha(ROOT / "Threnody.pck"), "Pack mismatch")
    profile = plistlib.loads(subprocess.check_output(
        ["security", "cms", "-D", "-i", str(app / "embedded.mobileprovision")]))
    check(profile["ExpirationDate"] > datetime.utcnow(), "Expired provisioning profile")
    check(profile.get("ProvisionedDevices"), "Select a registered device for development")
    prefix, app_id = profile["Entitlements"]["application-identifier"].split(".", 1)
    bundle = info["CFBundleIdentifier"]
    check(app_id == bundle or (app_id.endswith("*") and bundle.startswith(app_id[:-1])),
          "This profile does not cover the bundle identifier")
    print("Verified development signature and profile. Expiry (UTC)", profile["ExpirationDate"])


def build(team):
    check(sys.platform == "darwin", "Building an iPhone IPA requires macOS and Xcode")
    check(team is None or re.fullmatch("[A-Z0-9]{10}", team), "Invalid Apple team ID")
    subprocess.run(["xcrun", "--sdk", "iphoneos", "--show-sdk-version"], check=True)
    output = Path(tempfile.mkdtemp(prefix="iPhone-", dir=str(ROOT)))
    with tempfile.TemporaryDirectory(prefix="Threnody-") as tmp:
        tmp = Path(tmp)
        args = ["xcodebuild", "-project", str(PROJECT), "-scheme", NAME,
                "-sdk", "iphoneos", "-configuration", "Release",
                "-destination", "generic/platform=iOS", "-derivedDataPath", str(tmp / "build"),
                "-allowProvisioningUpdates", "CODE_SIGN_STYLE=Automatic",
                "CODE_SIGN_IDENTITY=Apple Development", "ONLY_ACTIVE_ARCH=NO"]
        if team:
            args.append("DEVELOPMENT_TEAM=" + team)
        subprocess.run(args + ["build"], cwd=ROOT, check=True)
        app = tmp / "build/Build/Products/Release-iphoneos/Threnody.app"
        validate_app(app)
        payload = tmp / "Payload"
        payload.mkdir()
        subprocess.run(["ditto", str(app), str(payload / app.name)], check=True)
        ipa = tmp / "Threnody.ipa"
        subprocess.run(["ditto", "-c", "-k", "--norsrc", "--keepParent", str(payload), str(ipa)],
                       check=True)
        with ZipFile(ipa) as archive:
            check(archive.testzip() is None, "Damaged IPA")
            for entry in ("Threnody", "Info.plist", "Threnody.pck",
                          "embedded.mobileprovision", "_CodeSignature/CodeResources"):
                archive.getinfo("Payload/Threnody.app/" + entry)
        count = split(ipa, output / "Parts")
        print("Verified", count, "parts at", output / "Parts")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--team", help="Optional Apple team ID, otherwise select your team in Xcode")
    parser.add_argument("--check", action="store_true", help="Check files only")
    args = parser.parse_args()
    try:
        preflight()
        if not args.check:
            build(args.team)
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as exc:
        parser.error(str(exc))
