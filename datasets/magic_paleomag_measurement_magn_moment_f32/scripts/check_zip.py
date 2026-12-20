#!/usr/bin/env python3
"""Validate one downloaded MagIC zip for a pinned contribution.

Usage: check_zip.py <zip_path> <contribution_id> <pinned_search_version>

Prints "<member>\t<member_bytes>\t<member_sha256>\t<members_in_zip>\t<file_version>" on
success. Exit status 3 means the pinned member is absent (the caller may retry
without only_latest); exit status 4 means the payload is not a readable zip
(truncated or an error page served with HTTP 200, observed transiently during
server overload), which the caller retries; any other failure is a semantic
rejection.
"""
from __future__ import annotations

import hashlib
import sys
import zipfile


def main() -> int:
    path, cid, version = sys.argv[1], sys.argv[2], sys.argv[3]
    try:
        zf = zipfile.ZipFile(path)
    except zipfile.BadZipFile as exc:
        print(f"not a zip: {exc}", file=sys.stderr)
        return 4
    member = f"{cid}/magic_contribution_{cid}.txt"
    names = zf.namelist()
    if member not in names:
        print(f"member {member} absent; zip holds {names[:12]}", file=sys.stderr)
        return 3
    try:
        data = zf.read(member)  # raises on CRC mismatch / truncation
    except (zipfile.BadZipFile, EOFError, OSError, ValueError) as exc:
        print(f"unreadable member: {exc}", file=sys.stderr)
        return 4
    text = data.decode("utf-8-sig", errors="replace")
    lines = text.splitlines()
    if not lines or not lines[0].startswith("tab") or lines[0].split("\t")[-1].strip() != "contribution":
        print("first block is not the contribution table", file=sys.stderr)
        return 2
    header = [h.strip() for h in lines[1].split("\t")]
    row = [c.strip() for c in lines[2].split("\t")] if len(lines) > 2 else []
    rec = dict(zip(header, row))
    # Older uploads carry only a description in the contribution block; the
    # member path then identifies the contribution.
    if "id" in rec and rec["id"] != cid:
        print(f"contribution block id {rec.get('id')!r} != pinned {cid}", file=sys.stderr)
        return 2
    # The search API "version" (per-reference upload counter) and the version
    # printed in the contribution block do not always agree (e.g. 20231: 6 vs
    # 1), so the file version is recorded, not enforced. Identity is the id.
    file_version = rec.get("version", "")
    print(f"{member}\t{len(data)}\t{hashlib.sha256(data).hexdigest()}\t{len(names)}\t{file_version}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
