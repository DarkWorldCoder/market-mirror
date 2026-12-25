"""Refresh the bundled Public Suffix List (backend/app/services/public_suffix_list.dat), used to show a sign-in
service's registrable domain (evil.co.uk, not co.uk). The app never fetches the list at runtime; run this by hand
now and then and commit the result.

Run: python backend/scripts/update_public_suffix_list.py
"""
import os
import urllib.request

SOURCE = "https://publicsuffix.org/list/public_suffix_list.dat"
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app", "services", "public_suffix_list.dat")


def main():
    request = urllib.request.Request(SOURCE, headers={"User-Agent": "MarketMirror-maintenance"})
    with urllib.request.urlopen(request, timeout=30) as response:
        text = response.read().decode("utf-8")
    lines = text.splitlines()
    version = next((line for line in lines if line.startswith("// VERSION:")), "// VERSION: unknown")
    head = ["// This Source Code Form is subject to the terms of the Mozilla Public",
            "// License, v. 2.0. If a copy of the MPL was not distributed with this",
            "// file, You can obtain one at https://mozilla.org/MPL/2.0/.",
            "//",
            f"// Public Suffix List, {SOURCE}",
            version,
            "// Bundled for MarketMirror with comments and blank lines removed (rules unchanged); never fetched at runtime.",
            "// Refresh: backend/scripts/update_public_suffix_list.py"]
    rules = [line.split()[0] for line in lines if line.strip() and not line.startswith("//")]
    if len(rules) < 5000:
        raise SystemExit(f"Only {len(rules)} rules downloaded; keeping the bundled list.")
    with open(OUT, "w", encoding="utf-8") as handle:
        handle.write("\n".join(head + rules) + "\n")
    print(f"wrote {len(rules)} rules to {os.path.normpath(OUT)}")


if __name__ == "__main__":
    main()
