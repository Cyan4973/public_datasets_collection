#!/usr/bin/env python3
"""Semantic validation of the fetched pressure-flow-circum-cpap 1.0.0 files.

- SHA256SUMS.txt, README.txt and LICENSE.txt match their pins; SHA256SUMS.txt
  has the pinned line count and its processed-data/ entries are exactly the 269
  pinned trial CSVs with the pinned hashes (README/LICENSE hashes too);
- LICENSE.txt is the CC BY 4.0 legal code; README.txt describes the Flow
  column, the 100 Hz rate and the processed-data layout;
- every trial CSV has the pinned size and SHA-256, is ASCII, and its first line
  is exactly the 7-column header containing 'Flow [L/s]'.
Writes download_inventory.json on success."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cpap_pins as P  # noqa: E402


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
    lines = [l for l in (d / "SHA256SUMS.txt").read_text("ascii").splitlines() if l.strip()]
    for line in lines:
        h, name = line.split(" ", 1)
        name = name.strip()
        if name in listed:
            raise SystemExit(f"SHA256SUMS.txt lists {name} twice")
        listed[name] = h
    if len(lines) != P.SHA256SUMS_LINES:
        raise SystemExit(f"SHA256SUMS.txt has {len(lines)} lines, pinned {P.SHA256SUMS_LINES}")
    processed = {n: h for n, h in listed.items() if n.startswith("processed-data/")}
    pinned = {rel: sha for rel, _s, _p, _b, _z, sha in P.TRIAL_PINS}
    if processed != pinned:
        raise SystemExit(f"SHA256SUMS.txt processed-data entries differ from pins: "
                         f"{sorted(set(processed) ^ set(pinned))[:5]}")
    for name, _size, sha in P.META_PINS[1:]:
        if listed.get(name) != sha:
            raise SystemExit(f"SHA256SUMS.txt hash for {name} differs from pin")

    lic = (d / "LICENSE.txt").read_text("utf-8")
    if "Creative Commons Attribution 4.0 International Public License" not in lic:
        errors.append("LICENSE.txt is not CC BY 4.0")
    readme = (d / "README.txt").read_text("utf-8", errors="replace")
    for needle in ("'Flow' [L/s]", "sampling rate was 100Hz", "processed-data", "inspiration is postive"):
        if needle not in readme:
            errors.append(f"README.txt lacks {needle!r}")

    header = P.HEADER.encode("ascii")
    inventory = []
    total = 0
    for rel, subj, peep, btype, size, sha in P.TRIAL_PINS:
        p = d / rel
        if not p.is_file() or p.stat().st_size != size:
            errors.append(f"{rel}: missing or wrong size")
            continue
        raw = p.read_bytes()
        if hashlib.sha256(raw).hexdigest() != sha:
            errors.append(f"{rel}: SHA-256 differs from pin")
            continue
        try:
            raw.decode("ascii")
        except UnicodeDecodeError:
            errors.append(f"{rel}: non-ASCII bytes")
            continue
        first = raw.split(b"\n", 1)[0].rstrip(b"\r")
        if first != header:
            errors.append(f"{rel}: header is {first[:100]!r}")
            continue
        total += size
        inventory.append({"file": rel, "subject": subj, "peep_cmh2o": peep, "breath_type": btype,
                          "size": size, "sha256": sha})
    if errors:
        raise SystemExit("download check failed:\n" + "\n".join(errors[:50]))
    if total != P.TRIAL_BYTES or len(inventory) != len(P.TRIAL_PINS):
        raise SystemExit("inventory totals differ from pins")
    (d / "download_inventory.json").write_text(json.dumps({
        "dataset_id": P.DATASET_ID,
        "trial_files": len(inventory),
        "trial_bytes": total,
        "files": inventory,
    }, indent=1) + "\n")
    print(f"download check ok: {len(inventory)} trial CSVs, {total} bytes; SHA256SUMS.txt, README.txt, LICENSE.txt pinned")
    return 0


if __name__ == "__main__":
    sys.exit(main())
