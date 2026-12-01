"""Verify an anonymous TEST Release download and produce its monotonic update feed."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

REPO = "Miguel19774/chicken-revenge-test-updates"
PACKAGE = "com.miguel.chickenrevenge.debug"
SIGNER = "fb8dcd962cff92eab4f2306db8c655ded45b2961a9e573d97037f9c25001c115"
HOSTS = {"github.com", "release-assets.githubusercontent.com"}
VERSION = re.compile(r"(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)", re.ASCII)
ROOT = Path(__file__).resolve().parent


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def asset_url_allowed(url):
    parts = urlsplit(url)
    return (parts.scheme == "https" and parts.hostname in HOSTS and parts.port in (None, 443)
            and parts.username is None and parts.password is None and not parts.fragment)


class ReleaseRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        require(asset_url_allowed(newurl), "Download redirected outside the app's HTTPS allowlist")
        return super().redirect_request(request, fp, code, msg, headers, newurl)


def download(url, size, expected, output):
    require(asset_url_allowed(url) and 0 < size <= 1024 ** 3, "Invalid URL or APK size")
    opener = build_opener(ReleaseRedirect())
    h = hashlib.sha256()
    length = 0
    with opener.open(Request(url, headers={"User-Agent": "ChickenRevenge-TEST-verifier"}), timeout=60) as src, output.open("wb") as dst:
        require(src.status == 200 and asset_url_allowed(src.url), "No anonymous release asset")
        while chunk := src.read(1024 * 1024):
            length += len(chunk)
            require(length <= size, "APK larger than candidate")
            dst.write(chunk)
            h.update(chunk)
    require(length == size and h.hexdigest() == expected, "APK size/SHA-256 differs from signed build")


def check_candidate(c, version):
    expected_name = f"ChickenRevenge-v{version}-TEST.apk"
    expected_url = f"https://github.com/{REPO}/releases/download/test-v{version}/{expected_name}"
    require(set(c) == {"schemaVersion","channel","packageName","versionCode","versionName","minSdk","critical","apkUrl","sizeBytes","sha256","changelog"}, "Unexpected metadata fields")
    require(c["schemaVersion"] == 1 and c["channel"] == "TEST" and c["packageName"] == PACKAGE, "Wrong package or channel")
    require(c["versionName"] == version+"-test-debug" and c["apkUrl"] == expected_url, "Unexpected version name or URL")
    require(type(c["versionCode"]) is int and 243 <= c["versionCode"] <= 2100000000, "Not newer than the bootstrap TEST")
    require(type(c["minSdk"]) is int and c["minSdk"] >= 26 and type(c["critical"]) is bool, "Invalid SDK or critical flag")
    require(type(c["sizeBytes"]) is int and 0 < c["sizeBytes"] <= 1024**3 and re.fullmatch("[0-9a-f]{64}", c["sha256"]), "Invalid size or hash")
    require(isinstance(c["changelog"], dict) and set(c["changelog"]) == {"ru","en"} and all(isinstance(t, str) and 0 < len(t) <= 2000 for t in c["changelog"].values()), "Missing localized changelog")


def verify_android(apk, c, build_tools):
    sig = subprocess.check_output([str(build_tools/"apksigner"),"verify","--verbose","--print-certs",str(apk)], text=True)
    certs = re.findall(r"^Signer #\d+ certificate SHA-256 digest:\s*([a-f0-9]+)$", sig, re.M)
    require(certs == [SIGNER] and re.search(r"^Verified using v[23] scheme.*: true$", sig, re.M), "Unexpected TEST signing identity or signature scheme")
    data = subprocess.check_output([str(build_tools/"aapt2"),"dump","badging",str(apk)], text=True)
    pkg = re.search(r"^package: name='([^']+)' versionCode='(\d+)' versionName='([^']+)'", data, re.M)
    sdk = re.search(r"^(?:minSdkVersion|sdkVersion):'(\d+)'", data, re.M)
    require(pkg and sdk and pkg.groups() == (PACKAGE,str(c["versionCode"]),c["versionName"]) and int(sdk[1]) == c["minSdk"], "APK manifest differs from candidate")


def publish_local(previous, candidate):
    if previous.exists():
        old = json.loads(previous.read_text())
        if old == candidate:
            return
        require(old.get("packageName") == PACKAGE and old.get("channel") == "TEST" and old["versionCode"] < candidate["versionCode"], "Refusing to replace a current/newer version or change channels")
    with tempfile.NamedTemporaryFile(mode="w", dir=previous.parent, delete=False, encoding="utf-8") as tmp:
        json.dump(candidate, tmp, ensure_ascii=False, indent=2)
        tmp.write("\n")
        name = tmp.name
    os.replace(name, previous)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tag")
    parser.add_argument("--build-tools", type=Path, required=True)
    args = parser.parse_args()
    require(args.tag.startswith("test-v") and VERSION.fullmatch(args.tag[6:]), "Invalid TEST release tag")
    version = args.tag[6:]
    candidate = json.loads((ROOT/"candidates"/(version+".version.json")).read_text())
    check_candidate(candidate, version)
    request = Request(f"https://api.github.com/repos/{REPO}/releases/tags/{args.tag}", headers={"User-Agent":"ChickenRevenge-TEST-verifier"})
    # Public GitHub API: anonymous and separate from the APK transport.
    from urllib.request import urlopen
    with urlopen(request, timeout=30) as response:
        release = json.load(response)
    require(release.get("tag_name") == args.tag and release.get("prerelease") is True and release.get("draft") is False, "Expected a public TEST prerelease")
    assets = [a for a in release["assets"] if a["browser_download_url"] == candidate["apkUrl"]]
    require(len(assets) == 1 and assets[0]["state"] == "uploaded" and assets[0]["size"] == candidate["sizeBytes"], "Missing complete release asset")
    if assets[0].get("digest"):
        require(assets[0]["digest"] == "sha256:"+candidate["sha256"], "Release asset digest mismatch")
    with tempfile.TemporaryDirectory() as tmp:
        apk = Path(tmp)/"candidate.apk"
        download(candidate["apkUrl"], candidate["sizeBytes"], candidate["sha256"], apk)
        verify_android(apk, candidate, args.build_tools)
    publish_local(ROOT/"version.json", candidate)
    print("Verified public TEST artifact, signing identity and update metadata", candidate["versionName"])


if __name__ == "__main__":
    main()
