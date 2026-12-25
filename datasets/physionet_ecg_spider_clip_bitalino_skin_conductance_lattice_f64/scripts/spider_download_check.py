#!/usr/bin/env python3
"""Semantic check of the ecg-spider-clip downloads; writes download_inventory.json.

- SHA256SUMS.txt matches its pin and lists exactly the pinned 57 VPxx/BitalinoGSR.txt
  hashes (plus LICENSE.txt);
- LICENSE.txt is the ODC-By text and matches its pin;
- every BitalinoGSR.txt matches its pin (size + SHA-256), is ASCII, and its first
  and last lines are '<decimal>\\t<hhmmss[.fff]>\\tRaw' CRLF rows;
- no stray .part or unexpected files.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

ROW_RE = re.compile(rb"^-?[0-9]+(\.[0-9]+)?\t[0-9]{6}(\.[0-9]+)?\tRaw\r$")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def fail(msg: str) -> None:
    print(f"download check FAILED: {msg}", file=sys.stderr)
    raise SystemExit(1)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--download-dir", required=True, type=Path)
    ap.add_argument("--pins-dir", required=True, type=Path)
    args = ap.parse_args()
    sys.path.insert(0, str(args.pins_dir))
    import spider_pins as p  # noqa: E402

    d = args.download_dir
    sums = d / "SHA256SUMS.txt"
    if sums.stat().st_size != p.SHA256SUMS_SIZE or sha256_file(sums) != p.SHA256SUMS_SHA256:
        fail("SHA256SUMS.txt does not match its pin")
    listed: dict[str, str] = {}
    for line in sums.read_text(encoding="ascii").splitlines():
        sha, _, name = line.partition(" ")
        listed[name] = sha
    gsr_listed = {n: s for n, s in listed.items() if n.endswith("/BitalinoGSR.txt")}
    pinned = {f"{vp}/BitalinoGSR.txt": sha for vp, _size, sha in p.GSR_PINS}
    if gsr_listed != pinned or len(pinned) != 57:
        fail("BitalinoGSR.txt entries of SHA256SUMS.txt differ from the 57 pins")
    if listed.get("LICENSE.txt") != p.LICENSE_SHA256:
        fail("LICENSE.txt hash in SHA256SUMS.txt differs from the pin")

    lic = d / "LICENSE.txt"
    lic_bytes = lic.read_bytes()
    if len(lic_bytes) != p.LICENSE_SIZE or hashlib.sha256(lic_bytes).hexdigest() != p.LICENSE_SHA256:
        fail("LICENSE.txt does not match its pin")
    if not lic_bytes.startswith(b"# ODC Attribution License (ODC-By)") or b"Open Data Commons Attribution License" not in lic_bytes:
        fail("LICENSE.txt is not the ODC-By text")

    inventory = {"release": "ecg-spider-clip 1.0.0", "base_url": p.BASE_URL, "files": []}
    total = 0
    for vp, size, sha in p.GSR_PINS:
        path = d / vp / "BitalinoGSR.txt"
        if not path.is_file():
            fail(f"missing {vp}/BitalinoGSR.txt")
        if path.stat().st_size != size or sha256_file(path) != sha:
            fail(f"{vp}/BitalinoGSR.txt does not match its pin")
        with path.open("rb") as fh:
            head = fh.read(4096)
            fh.seek(max(0, size - 4096))
            tail = fh.read()
        first = head.split(b"\n", 1)[0]
        if not tail.endswith(b"\r\n"):
            fail(f"{vp}: file does not end with CRLF")
        last = tail[:-1].rsplit(b"\n", 1)[-1]
        if not ROW_RE.match(first) or not ROW_RE.match(last):
            fail(f"{vp}: first/last row is not '<value>\\t<hhmmss.fff>\\tRaw' CRLF ({first[:60]!r} / {last[:60]!r})")
        try:
            head.decode("ascii")
            tail.decode("ascii")
        except UnicodeDecodeError:
            fail(f"{vp}: non-ASCII bytes")
        inventory["files"].append({"subject": vp, "path": f"{vp}/BitalinoGSR.txt", "size_bytes": size, "sha256": sha})
        total += size
    if total != p.GSR_TOTAL_BYTES:
        fail(f"GSR total {total} != pinned {p.GSR_TOTAL_BYTES}")

    allowed = {"SHA256SUMS.txt", "LICENSE.txt", "download_inventory.json"}
    allowed |= {f"{vp}/BitalinoGSR.txt" for vp, _s, _h in p.GSR_PINS}
    for path in d.rglob("*"):
        if path.is_file():
            rel = path.relative_to(d).as_posix()
            if rel.startswith("license/") and rel.endswith(".html"):
                continue
            if rel not in allowed:
                fail(f"unexpected file in download dir: {rel}")
    inventory["gsr_total_bytes"] = total
    (d / "download_inventory.json").write_text(json.dumps(inventory, indent=1) + "\n", encoding="utf-8")
    print(f"download check ok: {len(inventory['files'])} BitalinoGSR.txt files, {total} bytes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
