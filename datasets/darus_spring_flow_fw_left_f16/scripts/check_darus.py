#!/usr/bin/env python3
"""Check the DaRUS dataset metadata JSON (license evidence and file identity).

Usage: check_darus.py <darus_dataset.json>

Requires: dataset doi:10.18419/DARUS-3376, released version 2.0, license
'CC BY 4.0' (http://creativecommons.org/licenses/by/4.0), and the file
train_flow_FW_left.zip with id 199011, 47,214,992,751 bytes, MD5
5cf887fa4b2003909db31336ab917664, not restricted.
"""
from __future__ import annotations

import json
import sys

FILE_ID = 199011
FILE_NAME = "train_flow_FW_left.zip"
FILE_SIZE = 47214992751
FILE_MD5 = "5cf887fa4b2003909db31336ab917664"


def main() -> int:
    doc = json.load(open(sys.argv[1], encoding="utf-8"))
    if doc.get("status") != "OK":
        raise SystemExit(f"FATAL: DaRUS API status {doc.get('status')!r}")
    data = doc["data"]
    lv = data["latestVersion"]
    errors = []
    if str(data.get("persistentUrl", "")).lower() != "https://doi.org/10.18419/darus-3376":
        errors.append(f"persistentUrl {data.get('persistentUrl')!r}")
    if (lv.get("versionNumber"), lv.get("versionMinorNumber"), lv.get("versionState")) != (2, 0, "RELEASED"):
        errors.append(f"version {lv.get('versionNumber')}.{lv.get('versionMinorNumber')} {lv.get('versionState')}")
    lic = lv.get("license") or {}
    if lic.get("name") != "CC BY 4.0" or lic.get("uri") != "http://creativecommons.org/licenses/by/4.0":
        errors.append(f"license {lic!r}")
    files = [f for f in lv.get("files", []) if f.get("dataFile", {}).get("id") == FILE_ID]
    if len(files) != 1:
        errors.append(f"file id {FILE_ID} listed {len(files)} times")
    else:
        f = files[0]
        df = f["dataFile"]
        got = (df.get("filename"), df.get("filesize"), (df.get("checksum") or {}).get("value"), f.get("restricted"))
        if got != (FILE_NAME, FILE_SIZE, FILE_MD5, False):
            errors.append(f"file identity {got}")
    if errors:
        for e in errors:
            print(f"FATAL: DaRUS metadata mismatch: {e}", file=sys.stderr)
        return 1
    print(f"darus metadata ok: license {lic['name']} {lic['uri']}; {FILE_NAME} id={FILE_ID} size={FILE_SIZE} md5={FILE_MD5}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
