"""Check the browser libraries bundled in app/static/vendor/ against GitHub's advisory database.

Each folder is named <package>-<version> (for example pdfjs-4.10.38). The npm package name is
looked up from PACKAGES below. Exit code 1 if any bundled version has a published advisory.
Needs network access; uses only the standard library.
"""
import json
import os
import re
import sys
import urllib.request

PACKAGES = {"pdfjs": "pdfjs-dist", "docx-preview": "docx-preview", "jszip": "jszip"}
VENDOR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app", "static", "vendor")


def advisories(package: str, version: str):
    url = f"https://api.github.com/advisories?ecosystem=npm&affects={package}@{version}"
    req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json", "User-Agent": "vendor-advisory-check"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.load(resp)


def main() -> int:
    bad = 0
    for folder in sorted(os.listdir(VENDOR)):
        m = re.fullmatch(r"(?P<name>[a-z-]+)-(?P<version>\d+\.\d+\.\d+)", folder)
        if not m or m.group("name") not in PACKAGES:
            print(f"skip   {folder}")
            continue
        package, version = PACKAGES[m.group("name")], m.group("version")
        found = advisories(package, version)
        status = "OK    " if not found else "VULN  "
        print(f"{status} {package}@{version} " + ", ".join(f"{a['ghsa_id']} ({a['severity']})" for a in found))
        bad += bool(found)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
