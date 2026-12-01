#!/usr/bin/env python3
"""Semantic validation of the CVES 1.0.0 head-up-tilt downloads.

Checks, in order:
- SHA256SUMS.txt is the pinned 3-entry release list and its entry for the
  conversion notebook matches the downloaded notebook;
- RECORDS lists exactly the 68 pinned head-up-tilt records (each twice
  upstream; the set is compared), and the 36 kept records are exactly those
  with subject number <= 295;
- every header has the pinned size/SHA-256 and declares 10 signals at 500 Hz,
  the pinned nsamp, WFDB format 16 for every signal in one .dat, the signal
  names marker, ecg, abp, mcar, mcal, radi, thermst, flow_rate, o2, co2, and
  units cm/s for mcar and mcal;
- every .dat has size nsamp * 10 * 2, the pinned S3 ETag (a mismatching .dat
  is deleted so the next download.sh run refetches it), a first frame equal to
  the header initial values, and a 16-bit sum equal to the header checksum
  for all 10 signals.
Writes download_inventory.json with size and SHA-256 of every pinned file.
"""
from __future__ import annotations

import argparse
import array
import hashlib
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cves_pins as pins  # noqa: E402


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(8 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def parse_header(text: str) -> tuple[list[str], list[list[str]]]:
    lines = [line for line in text.splitlines() if line.strip() and not line.startswith("#")]
    return lines[0].split(), [line.split() for line in lines[1:]]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--download-dir", type=Path, required=True)
    args = parser.parse_args()
    root: Path = args.download_dir
    inventory: dict[str, dict] = {}

    def record_file(rel: str, path: Path) -> str:
        sha = sha256_file(path)
        inventory[rel] = {"bytes": path.stat().st_size, "sha256": sha}
        return sha

    sums = root / "SHA256SUMS.txt"
    if record_file("SHA256SUMS.txt", sums) != pins.SHA256SUMS_SHA256:
        raise SystemExit("SHA256SUMS.txt differs from pin")
    official = {}
    for line in sums.read_text(encoding="ascii").splitlines():
        if line.strip():
            match = re.fullmatch(r"([0-9a-f]{64}) +(\S+)", line.strip())
            if not match:
                raise SystemExit(f"unparseable SHA256SUMS line {line!r}")
            official[match.group(2)] = match.group(1)
    if official.get(pins.NOTEBOOK_NAME) != pins.NOTEBOOK_SHA256:
        raise SystemExit("SHA256SUMS entry for the conversion notebook differs from pin")
    if record_file(pins.NOTEBOOK_NAME, root / pins.NOTEBOOK_NAME) != pins.NOTEBOOK_SHA256:
        raise SystemExit("conversion notebook SHA-256 mismatch")
    notebook = (root / pins.NOTEBOOK_NAME).read_text(encoding="utf-8")
    for needle in ("SB.dat", "'mcar', 'mcal'", ">f4", "fmt=['16'] * 10"):
        if needle not in notebook:
            raise SystemExit(f"conversion notebook lacks expected text {needle!r}")

    if record_file("RECORDS", root / "RECORDS") != pins.RECORDS_SHA256:
        raise SystemExit("RECORDS SHA-256 mismatch")
    listed = {
        line.strip().rsplit("/", 1)[-1]
        for line in (root / "RECORDS").read_text(encoding="ascii").splitlines()
        if line.strip().startswith(pins.GROUP_DIR + "/")
    }
    expected = {row["record_id"] for row in pins.record_rows()}
    if listed != expected:
        raise SystemExit(f"RECORDS head-up-tilt set differs from pins: {sorted(listed ^ expected)}")
    kept_ids = {row["record_id"] for row in pins.kept_record_rows()}
    if len(listed) != 68 or kept_ids != {r for r in listed if int(r[1:5]) <= pins.MAX_SUBJECT_NUMBER}:
        raise SystemExit("kept records are not the RECORDS head-up-tilt subset with subject number <= 295")

    swap = sys.byteorder != "little"
    for row in pins.kept_record_rows():
        rec = row["record_id"]
        hea = root / "hea" / f"{rec}.hea"
        dat = root / "dat" / f"{rec}.dat"
        if hea.stat().st_size != row["hea_bytes"] or record_file(f"hea/{rec}.hea", hea) != row["hea_sha256"]:
            raise SystemExit(f"{hea.name}: size/SHA-256 mismatch")
        head, sigs = parse_header(hea.read_text(encoding="ascii"))
        if head[:4] != [rec, str(pins.N_SIGNALS), str(pins.SAMPLING_HZ), str(row["nsamp"])]:
            raise SystemExit(f"{hea.name}: record line {head} differs from pins")
        names = tuple(s[8] for s in sigs)
        if names != pins.SIGNAL_NAMES:
            raise SystemExit(f"{hea.name}: signal names {names}")
        for s in sigs:
            if s[0] != f"{rec}.dat" or s[1] != "16" or s[3] != "16" or s[4] != "0" or s[7] != "0":
                raise SystemExit(f"{hea.name}: unexpected signal spec {s}")
        for name, idx in pins.KEPT_CHANNELS:
            if not sigs[idx][2].endswith("/" + pins.MCA_UNITS_LABEL):
                raise SystemExit(f"{hea.name}: {name} units {sigs[idx][2]}")
        if dat.stat().st_size != row["dat_bytes"] or row["dat_bytes"] != row["nsamp"] * pins.N_SIGNALS * 2:
            raise SystemExit(f"{dat.name}: size mismatch")
        if pins.s3_etag(dat) != row["dat_etag"]:
            dat.unlink()
            raise SystemExit(f"{dat.name}: S3 ETag mismatch; deleted, rerun download.sh")
        record_file(f"dat/{rec}.dat", dat)
        values = array.array("h")
        values.frombytes(dat.read_bytes())
        if swap:
            values.byteswap()
        for i, s in enumerate(sigs):
            channel = values[i :: pins.N_SIGNALS]
            if len(channel) != row["nsamp"] or channel[0] != int(s[5]):
                raise SystemExit(f"{dat.name}: signal {s[8]} length/initial value mismatch")
            if sum(channel) % 65536 != int(s[6]) % 65536:
                raise SystemExit(f"{dat.name}: WFDB checksum mismatch for {s[8]}")
        print(f"ok record={rec} nsamp={row['nsamp']} checksums=10/10")

    for path in sorted((root / "license").glob("*.html")):
        record_file(f"license/{path.name}", path)
    (root / "download_inventory.json").write_text(json.dumps(inventory, indent=1, sort_keys=True) + "\n")
    stray = sorted(
        p.relative_to(root).as_posix() for d in ("hea", "dat") for p in (root / d).iterdir()
        if p.relative_to(root).as_posix() not in inventory
    )
    if stray:
        raise SystemExit(f"undeclared files in download dir: {stray}")
    print(f"download check ok: {len(inventory)} files")


if __name__ == "__main__":
    main()
