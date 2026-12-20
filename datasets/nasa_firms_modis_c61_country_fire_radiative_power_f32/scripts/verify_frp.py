#!/usr/bin/env python3
"""Independent verification of the FIRMS MODIS FRP float32 samples.

Usage: verify_frp.py <recipe_dir> <data_dir>

Re-derives every sample from the local zips with a separate parser (plain
line splitting and integer decimal parsing, no csv module and no float()
on the text), re-applies the same row-validity and row-floor policy, and
compares the expected float32 bytes with each sample file. Also checks the
index schema, the sample set, the stored-value lattice, non-degeneracy,
repository floors and the manifest counts.
"""
from __future__ import annotations

import hashlib
import json
import math
import struct
import sys
import tomllib
import zipfile
from pathlib import Path

DATASET_ID = "nasa_firms_modis_c61_country_fire_radiative_power_f32"
SERIES_ID = "modis_fire_radiative_power_mw_f32"
ROW_FLOOR = 5000
PINNED_VERSION = b"6.2"
HEADER = (b"latitude,longitude,brightness,scan,track,acq_date,acq_time,satellite,"
          b"instrument,confidence,version,bright_t31,frp,daynight,type")
INDEX_KEYS = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width",
              "endianness", "element_size_bytes", "sample_size_bytes", "value_count"]
DIGITS = frozenset(b"0123456789")


def tenths(text: bytes, where: str) -> int:
    """Parse b'123', b'123.4' or a negative b'-12.3' into integer tenths.

    Anything else is rejected, including negative zero (b'-0', b'-0.0')."""
    if text[:1] == b"-":
        if text[1:2] == b"-":
            raise SystemExit(f"{where}: bad frp {text!r}")
        t = tenths(text[1:], where)
        if t == 0:
            raise SystemExit(f"{where}: negative zero frp {text!r}")
        return -t
    whole, dot, frac = text.partition(b".")
    if not whole or not set(whole) <= DIGITS or (len(whole) > 1 and whole[:1] == b"0"):
        raise SystemExit(f"{where}: bad frp {text!r}")
    if dot:
        if len(frac) != 1 or frac[0] not in DIGITS:
            raise SystemExit(f"{where}: frp {text!r} not on the 0.1 lattice")
        return int(whole) * 10 + (frac[0] - 48)
    return int(whole) * 10


def expected_member(zf: zipfile.ZipFile, name: str, year: int) -> tuple[list[int], bytes]:
    data = zf.read(name)
    lines = data.split(b"\n")
    if lines and lines[-1] == b"":
        lines.pop()
    if not lines or lines[0].rstrip(b"\r") != HEADER:
        raise SystemExit(f"{name}: header mismatch")
    out = []
    ypfx = f"{year}-".encode()
    version = None
    for i, line in enumerate(lines[1:], start=2):
        f = line.rstrip(b"\r").split(b",")
        where = f"{name}:{i}"
        if len(f) != 15:
            raise SystemExit(f"{where}: {len(f)} fields")
        if version is None:
            version = f[10]
            a, dot, b = version.partition(b".")
            if not (dot and a and b and set(a) <= DIGITS and set(b) <= DIGITS):
                raise SystemExit(f"{where}: malformed version {version!r}")
        if f[10] != version or f[8] != b"MODIS" or f[7] not in (b"Terra", b"Aqua"):
            raise SystemExit(f"{where}: version/instrument/satellite {f[10]!r}/{f[8]!r}/{f[7]!r}")
        if not f[5].startswith(ypfx) or f[14] not in (b"0", b"1", b"2", b"3"):
            raise SystemExit(f"{where}: acq_date/type {f[5]!r}/{f[14]!r}")
        out.append(tenths(f[12], where))
    return out, version


def main() -> int:
    recipe_dir = Path(sys.argv[1]).resolve()
    data_dir = Path(sys.argv[2]).resolve()
    manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text())
    if manifest["dataset_id"] != DATASET_ID:
        raise SystemExit("manifest dataset_id mismatch")
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        raise SystemExit("manifest must declare exactly the one primary FRP series")
    series = series[0]

    index_path = data_dir / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(l) for l in index_path.read_text().splitlines() if l.strip()]
    by_path = {}
    for r in rows:
        for k in INDEX_KEYS:
            if k not in r:
                raise SystemExit(f"index row missing {k}: {r.get('sample_path')}")
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["endianness"],
                r["element_size_bytes"], r.get("float_format")) != (
                DATASET_ID, SERIES_ID, "float", 32, "little", 4, "ieee754"):
            raise SystemExit(f"index row schema mismatch: {r['sample_path']}")
        if r["sample_path"] in by_path:
            raise SystemExit(f"duplicate index row {r['sample_path']}")
        by_path[r["sample_path"]] = r

    series_dir = data_dir / "samples" / DATASET_ID / SERIES_ID
    on_disk = {str(p.relative_to(data_dir)) for p in series_dir.rglob("*") if p.is_file()}
    if on_disk != set(by_path):
        raise SystemExit(f"sample files and index disagree: extra={sorted(on_disk - set(by_path))[:5]} "
                         f"missing={sorted(set(by_path) - on_disk)[:5]}")

    seen = set()
    resources = (recipe_dir / "scripts" / "resources.tsv").read_text().splitlines()[1:]
    digests = []
    skipped_version: list[str] = []
    negatives: list[str] = []
    for line in resources:
        year_s, zip_bytes, _md5, _ce, csv_members, _unc = line.split("\t")
        year = int(year_s)
        zpath = data_dir / "downloads" / DATASET_ID / f"modis_{year}_all_countries.zip"
        if zpath.stat().st_size != int(zip_bytes):
            raise SystemExit(f"{zpath}: size mismatch")
        with zipfile.ZipFile(zpath) as zf:
            names = [n for n in zf.namelist() if n.endswith(".csv")]
            if len(names) != int(csv_members):
                raise SystemExit(f"{zpath}: member count mismatch")
            emitted = 0
            for name in names:
                tens, version = expected_member(zf, name, year)
                member = name.rsplit("/", 1)[1]
                rel = f"samples/{DATASET_ID}/{SERIES_ID}/{member[:-4]}.bin"
                if version != PINNED_VERSION or len(tens) < ROW_FLOOR:
                    if rel in by_path:
                        raise SystemExit(f"{rel}: emitted although version {version!r} or "
                                         f"{len(tens)} rows < {ROW_FLOOR} excludes it")
                    if version is not None and version != PINNED_VERSION:
                        skipped_version.append(f"{member}:{version.decode()}:{len(tens)}")
                    continue
                if rel not in by_path:
                    raise SystemExit(f"{rel}: qualifying member ({len(tens)} rows) not emitted")
                expected = struct.pack(f"<{len(tens)}f", *(t / 10 for t in tens))
                actual = (data_dir / rel).read_bytes()
                if actual != expected:
                    raise SystemExit(f"{rel}: bytes differ from independent re-derivation")
                r = by_path[rel]
                if r["value_count"] != len(tens) or r["sample_size_bytes"] != 4 * len(tens):
                    raise SystemExit(f"{rel}: index counts wrong")
                stored = struct.unpack(f"<{len(tens)}f", actual)
                if any(not math.isfinite(v) for v in stored):
                    raise SystemExit(f"{rel}: non-finite value")
                neg = sum(1 for t in tens if t < 0)
                if neg != sum(1 for v in stored if v < 0) or r.get("negative_count") != neg:
                    raise SystemExit(f"{rel}: negative_count mismatch")
                if neg:
                    negatives.append(f"{member}:{neg}")
                for v in stored[:: max(1, len(stored) // 5000)]:
                    if struct.unpack("<f", struct.pack("<f", round(v * 10) / 10))[0] != v:
                        raise SystemExit(f"{rel}: stored value {v} off the 0.1 lattice")
                if len(set(tens)) < 2:
                    raise SystemExit(f"{rel}: constant series")
                if r.get("min") != min(stored) or r.get("max") != max(stored):
                    raise SystemExit(f"{rel}: index min/max disagree with stored float32")
                seen.add(rel)
                emitted += 1
                digests.append(hashlib.sha256(actual).hexdigest())
            print(f"verified year={year} emitted={emitted}", flush=True)
    if seen != set(by_path):
        raise SystemExit(f"index rows not traced to a source member: {sorted(set(by_path) - seen)[:5]}")
    if len(set(digests)) != len(digests):
        raise SystemExit("duplicate sample payloads detected")

    print(f"samples containing negative source frp values: {negatives}")
    if sum(int(x.rsplit(":", 1)[1]) for x in negatives) > 100:
        raise SystemExit("unexpectedly many negative frp values; re-check the source")
    print(f"members excluded for non-pinned version: {len(skipped_version)} {skipped_version}")
    total_values = sum(r["value_count"] for r in rows)
    total_bytes = sum(r["sample_size_bytes"] for r in rows)
    counts = sorted(r["value_count"] for r in rows)
    median = counts[len(counts) // 2]
    if total_values < 10_000 or median < 1_000:
        raise SystemExit("repository floors not met")
    if total_bytes > 1_000_000_000:
        raise SystemExit("primary output exceeds 1 GB")
    if series["sample_count"] != len(rows) or series["total_size_bytes"] != total_bytes:
        raise SystemExit(f"manifest counts {series['sample_count']}/{series['total_size_bytes']} "
                         f"!= realized {len(rows)}/{total_bytes}")
    print(f"verify_ok samples={len(rows)} values={total_values} bytes={total_bytes} median={median}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
