#!/usr/bin/env python3
"""Semantic validation of the fetched body-sway-music-vr 1.0.0 files.

- SHA256SUMS.txt lists exactly the pinned 335 trial CSVs, README.txt,
  LICENSE.txt and the zero-byte S19/ECRNOTCOLLECTED.txt placeholder, with the
  pinned hashes;
- every pinned file is present with the pinned size and SHA-256;
- LICENSE.txt is the ODC Attribution License, README.txt names the Bertec
  balance plate, the 1000 Hz rate and the COPy column;
- every trial CSV starts with the exact header line 'Time,Fz,Mx,My,CoPx,CoPy'
  + CRLF, ends with CRLF, is pure ASCII and its first data row starts at
  Time 0.000000 with six 6-decimal tokens.
Writes download_inventory.json on success."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bodysway_pins as P  # noqa: E402

ROW_RE = re.compile(rb"^-?\d+\.\d{6}(,-?\d+\.\d{6}){5}$")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--download-dir", required=True, type=Path)
    args = ap.parse_args()
    d = args.download_dir
    errors: list[str] = []

    for name, size, sha in P.META_PINS:
        p = d / name
        if not p.is_file() or p.stat().st_size != size or sha256_file(p) != sha:
            errors.append(f"{name}: missing or size/SHA-256 differs from pin")
    if errors:
        raise SystemExit("\n".join(errors))

    listed: dict[str, str] = {}
    for line in (d / "SHA256SUMS.txt").read_text("ascii").splitlines():
        if not line.strip():
            continue
        h, name = line.split()
        if name in listed:
            raise SystemExit(f"SHA256SUMS.txt lists {name} twice")
        listed[name] = h
    expected = {name: sha for name, _, sha in P.META_PINS if name != "SHA256SUMS.txt"}
    expected[P.PLACEHOLDER[0]] = P.PLACEHOLDER[2]
    for rel, _, _, _, sha in P.TRIAL_PINS:
        expected[rel] = sha
    if listed != expected:
        extra = sorted(set(listed) - set(expected))
        missing = sorted(set(expected) - set(listed))
        changed = sorted(k for k in set(listed) & set(expected) if listed[k] != expected[k])
        raise SystemExit(f"SHA256SUMS.txt differs from pins: extra={extra} missing={missing} changed={changed}")

    lic = (d / "LICENSE.txt").read_text("utf-8")
    if "ODC Attribution License (ODC-By)" not in lic:
        errors.append("LICENSE.txt is not the ODC Attribution License")
    readme = (d / "README.txt").read_text("utf-8", errors="replace")
    for needle in ("Bertec", "1000 Hz", "COPy", "anterior-posterior center of pressure"):
        if needle not in readme:
            errors.append(f"README.txt lacks {needle!r}")

    header = (P.HEADER + "\r\n").encode("ascii")
    inventory = []
    total = 0
    for rel, subj, cond, size, sha in P.TRIAL_PINS:
        p = d / rel
        if not p.is_file() or p.stat().st_size != size:
            errors.append(f"{rel}: missing or wrong size")
            continue
        raw = p.read_bytes()
        if hashlib.sha256(raw).hexdigest() != sha:
            errors.append(f"{rel}: SHA-256 differs from pin")
            continue
        if not raw.startswith(header):
            errors.append(f"{rel}: header is not {P.HEADER!r}+CRLF: {raw[:40]!r}")
            continue
        if not raw.endswith(b"\r\n"):
            errors.append(f"{rel}: does not end with CRLF")
            continue
        try:
            raw.decode("ascii")
        except UnicodeDecodeError:
            errors.append(f"{rel}: non-ASCII bytes")
            continue
        first = raw[len(header):raw.index(b"\r\n", len(header))]
        if not ROW_RE.match(first) or not first.startswith(b"0.000000,"):
            errors.append(f"{rel}: first data row malformed: {first[:80]!r}")
            continue
        total += size
        inventory.append({"file": rel, "subject": subj, "condition": cond, "size": size, "sha256": sha})
    if errors:
        raise SystemExit("download check failed:\n" + "\n".join(errors[:50]))
    if total != P.TRIAL_BYTES or len(inventory) != len(P.TRIAL_PINS):
        raise SystemExit("inventory totals differ from pins")
    (d / "download_inventory.json").write_text(json.dumps({
        "dataset_id": P.DATASET_ID,
        "trial_files": len(inventory),
        "trial_bytes": total,
        "placeholder_not_fetched": P.PLACEHOLDER[0],
        "files": inventory,
    }, indent=1) + "\n")
    print(f"download check ok: {len(inventory)} trial CSVs, {total} bytes; SHA256SUMS.txt, README.txt, LICENSE.txt pinned")
    return 0


if __name__ == "__main__":
    sys.exit(main())
