#!/usr/bin/env python3
"""IMAP HIT L1A counts-sectored -> per-day uint16 H (proton) sector-count samples.

Subcommands (pure standard library):

* ``check-license FILE``   NASA Science Data license page must carry the CC0
  sentence for NASA-led mission data.
* ``check-spase FILE``     SPASE IMAP record must name IMAP and CC0-1.0.
* ``md5 FILE HEX``         exit 0 iff MD5(FILE) == HEX (S3 single-part ETag).
* ``validate --file F --day D --version V``  full structural + value check of
  one daily file; exit 0 = valid, 1 = invalid (there is no day-drop policy:
  every pinned day must decode, see below).
* ``build``                decode every pinned day, write samples, the index
  and filtered/<id>/ingest_stats.json.

Decode (see README / manifest). HIT rotates the species / energy range of its
onboard sectored rates every minute in a 10-minute cycle; the L1A product
stores each minute's 15 x 8 raw sector-rate block in the slot of the species
array it belongs to and fills every other slot with the CDF_INT8 FILLVAL
(-2**63). For H (protons) the slot is the energy range k = hdr_minute_cnt % 10
for k in {0, 1, 2} (1.8-3.6, 4-6, 6-10 MeV/n); minutes with
hdr_minute_cnt % 10 >= 3 carry no H block. For every record in epoch order we
therefore keep h_sectored_counts[r, k, :, :] (15 azimuth x 8 zenith, zenith
fastest) when k < 3. Fatal checks (identical in verify_samples.py):

* at most 432 H blocks per day (432 = complete day); telemetry gaps are kept
  as gaps: between consecutive records the epoch step must be a whole number
  n >= 1 of minutes (+- 5 s) and hdr_minute_cnt must advance by n modulo 240,
  so the energy-range slot of every block stays tied to its minute; a day
  must hold at least one H block;
* the kept block is fully non-fill and every other H slot fully fill;
* the kept block equals the raw ``sectorates`` row of the same record;
* 0 <= value <= 8191 (``decompress_rates_16_to_32`` in imap_processing is the
  identity only below 8192; a larger value would be a decompressed 32-bit
  quantity, not the native 16-bit telemetry word, so the build fails rather
  than clipping);
* epoch strictly increasing and inside the UTC day +- 600 s;
  hdr_dynamic_threshold_state never its fill 255.

Values are written unchanged as little-endian uint16. The per-block
hdr_dynamic_threshold_state is written as an auxiliary uint8 sample (one byte
per H block, same order).
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import struct
import sys
from collections import Counter
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import cdf3  # noqa: E402

DATASET_ID = "imap_hit_l1a_sectored_proton_counts_u16"
SERIES_ID = "h_sectored_counts_u16"
AUX_ID = "dynamic_threshold_state_u8"
N_RANGES = 3
N_AZ, N_ZEN = 15, 8
BLOCK = N_AZ * N_ZEN           # 120 sector values per minute block
FILL_I8 = -(2**63)
FILL_U1 = 255
MAX_IDENTITY = 8191            # decompress_rates_16_to_32 identity range
MINUTE_MOD = 240
CYCLE = 10
BLOCKS_PER_DAY = 432
SLACK_NS = 600 * 10**9
MINUTE_NS = 60 * 10**9
STEP_TOL_NS = 5 * 10**9        # observed epoch jitter is +- 0.5 s
EXPECTED_GLOBALS = {
    "Logical_source": "imap_hit_l1a_counts-sectored",
    "Data_type": "L1A_counts>Level-1A Sectored Counts",
    "Mission_group": "IMAP",
    "Project": "STP>Solar Terrestrial Probes",
}
RULES_OF_USE = ("All IMAP data products are publicly released and citable for use in publications. "
                "Please consult the IMAP team publications and personnel for further details on "
                "production, processing, and usage of these data.")
LICENSE_SENTENCE = ("Unless the data file is marked with a restrictive notice or license, data that is "
                    "provided from a NASA-led mission including observations, engineering, calibration, "
                    "and auxiliary data are licensed as Creative Commons Zero")
# Unix seconds of 2000-01-01T11:58:55.816 UTC (= TT2000 zero); TAI-UTC = 37 s
# since 2017-01-01 (32 s at J2000), so TT2000 = (unix - J2000_UNIX) + 5 s.
J2000_UNIX_NS = 946727935816000000
LEAP_EXTRA_NS = 5 * 10**9


def tt2000_midnight(day: str) -> int:
    d = dt.date(int(day[:4]), int(day[4:6]), int(day[6:]))
    if d < dt.date(2017, 1, 1):
        raise cdf3.CDFError("leap-second table covers 2017+ only")
    unix_ns = int(dt.datetime(d.year, d.month, d.day, tzinfo=dt.timezone.utc).timestamp()) * 10**9
    return unix_ns - J2000_UNIX_NS + LEAP_EXTRA_NS


def structural_check(cdf: cdf3.CDF, day: str, version: str) -> None:
    if cdf.container.get("whole_file_compression"):
        raise cdf3.CDFError("unexpected whole-file compression")
    if cdf.byte_order != "<" or not cdf.row_major:
        raise cdf3.CDFError(f"expected little-endian row-major CDF (encoding {cdf.encoding})")
    g = cdf.global_attributes
    for key, want in EXPECTED_GLOBALS.items():
        if g.get(key) != [want]:
            raise cdf3.CDFError(f"global {key}={g.get(key)!r}, expected {want!r}")
    lfid = f"imap_hit_l1a_counts-sectored_{day}_{version}"
    if g.get("Logical_file_id") != [lfid]:
        raise cdf3.CDFError(f"Logical_file_id {g.get('Logical_file_id')!r} != {lfid}")
    if g.get("Start_date") != [day] or g.get("Data_version") != [version[1:]]:
        raise cdf3.CDFError("Start_date / Data_version do not match the pinned file")
    if g.get("Rules_of_use") != [RULES_OF_USE]:
        raise cdf3.CDFError(f"Rules_of_use changed: {g.get('Rules_of_use')!r}")
    v = cdf.variables
    for name in ("epoch", "h_sectored_counts", "sectorates", "hdr_minute_cnt", "hdr_dynamic_threshold_state"):
        if name not in v:
            raise cdf3.CDFError(f"variable {name} missing")
    e, h, s = v["epoch"], v["h_sectored_counts"], v["sectorates"]
    m, d = v["hdr_minute_cnt"], v["hdr_dynamic_threshold_state"]
    if e.data_type != 33 or e.dims:
        raise cdf3.CDFError("epoch is not a scalar CDF_TIME_TT2000")
    if h.data_type != 8 or h.dims != [N_RANGES, N_AZ, N_ZEN] or not h.record_varies:
        raise cdf3.CDFError(f"h_sectored_counts layout changed: type {h.data_type} dims {h.dims}")
    if (h.attributes.get("DEPEND_1"), h.attributes.get("DEPEND_2"), h.attributes.get("DEPEND_3")) != \
            ("h_energy_mean", "azimuth", "zenith"):
        raise cdf3.CDFError("h_sectored_counts DEPEND_1/2/3 changed")
    if h.attributes.get("FILLVAL") != FILL_I8:
        raise cdf3.CDFError(f"h_sectored_counts FILLVAL changed: {h.attributes.get('FILLVAL')!r}")
    if s.data_type != 8 or s.dims != [N_AZ, N_ZEN] or not s.record_varies:
        raise cdf3.CDFError(f"sectorates layout changed: type {s.data_type} dims {s.dims}")
    if m.data_type != 8 or m.dims or not m.record_varies:
        raise cdf3.CDFError("hdr_minute_cnt layout changed")
    if d.data_type != 11 or d.dims or not d.record_varies:
        raise cdf3.CDFError("hdr_dynamic_threshold_state layout changed")
    if not (e.max_rec == h.max_rec == s.max_rec == m.max_rec == d.max_rec) or e.max_rec < 0:
        raise cdf3.CDFError("record counts of epoch/h_sectored_counts/sectorates/headers differ")


def decode_day(raw: bytes, day: str, version: str) -> tuple[bytes, bytes, dict]:
    """Return (uint16 LE primary payload, uint8 aux payload, stats); raise CDFError on any violation."""
    cdf = cdf3.CDF(raw)
    structural_check(cdf, day, version)
    epochs, _ = cdf.read_values("epoch")
    minutes, _ = cdf.read_values("hdr_minute_cnt")
    dts, _ = cdf.read_values("hdr_dynamic_threshold_state")
    h, hstats = cdf.read_values("h_sectored_counts")
    sect, _ = cdf.read_values("sectorates")
    nrec = len(epochs)
    if len(minutes) != nrec or len(dts) != nrec or len(h) != nrec * N_RANGES * BLOCK or len(sect) != nrec * BLOCK:
        raise cdf3.CDFError("variable lengths disagree")
    mid = tt2000_midnight(day)
    if any(b <= a for a, b in zip(epochs, epochs[1:])):
        raise cdf3.CDFError("epoch not strictly increasing")
    if epochs[0] < mid - SLACK_NS or epochs[-1] > mid + 86400 * 10**9 + SLACK_NS:
        raise cdf3.CDFError(f"epochs outside the UTC day: {(epochs[0]-mid)/1e9:.0f}..{(epochs[-1]-mid)/1e9:.0f} s")
    if any(not 0 <= x < MINUTE_MOD for x in minutes):
        raise cdf3.CDFError("hdr_minute_cnt outside 0..239")
    gaps, missing = 0, 0
    for i in range(1, nrec):
        step = epochs[i] - epochs[i - 1]
        n = (step + MINUTE_NS // 2) // MINUTE_NS
        if n < 1 or abs(step - n * MINUTE_NS) > STEP_TOL_NS:
            raise cdf3.CDFError(f"record {i}: epoch step {step / 1e9:.3f} s is not a whole number of minutes")
        if (minutes[i] - minutes[i - 1]) % MINUTE_MOD != n % MINUTE_MOD:
            raise cdf3.CDFError(f"record {i}: hdr_minute_cnt {minutes[i-1]} -> {minutes[i]} "
                                f"disagrees with an epoch step of {n} min")
        if n > 1:
            gaps += 1
            missing += n - 1
    values: list[int] = []
    aux = bytearray()
    ranges: list[int] = []
    for r in range(nrec):
        k = minutes[r] % CYCLE
        base = r * N_RANGES * BLOCK
        for j in range(N_RANGES):
            blk = h[base + j * BLOCK : base + (j + 1) * BLOCK]
            if j == k:
                if FILL_I8 in blk:
                    raise cdf3.CDFError(f"record {r}: partial H block (fill inside slot {k})")
                if list(blk) != list(sect[r * BLOCK : (r + 1) * BLOCK]):
                    raise cdf3.CDFError(f"record {r}: H block differs from raw sectorates")
                lo, hi = min(blk), max(blk)
                if lo < 0 or hi > MAX_IDENTITY:
                    raise cdf3.CDFError(f"record {r}: H count {lo}..{hi} outside 0..{MAX_IDENTITY} "
                                        "(16->32 decompression not identity); refusing to clip")
                values.extend(blk)
                if dts[r] == FILL_U1:
                    raise cdf3.CDFError(f"record {r}: dynamic threshold state is fill")
                aux.append(dts[r])
                ranges.append(k)
            elif any(x != FILL_I8 for x in blk):
                raise cdf3.CDFError(f"record {r}: non-fill H slot {j} in a minute whose slot is {k}")
    if not 1 <= len(ranges) <= BLOCKS_PER_DAY:
        raise cdf3.CDFError(f"{len(ranges)} H blocks, expected 1..{BLOCKS_PER_DAY}")
    cnt = Counter(values)
    st = {
        "records": nrec,
        "h_blocks": len(ranges),
        "gaps": gaps,
        "missing_minutes": missing,
        "values": len(values),
        "min": min(values),
        "max": max(values),
        "zero_count": cnt[0],
        "distinct": len(cnt),
        "top_value_share": round(cnt.most_common(1)[0][1] / len(values), 6),
        "max_per_energy_range": [max(values[i * BLOCK + x] for i in range(len(ranges)) if ranges[i] == k
                                     for x in range(BLOCK)) for k in range(N_RANGES)],
        "dynamic_threshold_state_counts": {str(k): v for k, v in sorted(Counter(aux).items())},
        "cvvr_blocks": hstats["cvvr_blocks"],
        "first_epoch_tt2000": epochs[0],
        "last_epoch_tt2000": epochs[-1],
    }
    return struct.pack(f"<{len(values)}H", *values), bytes(aux), st


def md5_ok(path: str, want: str) -> bool:
    h = hashlib.md5()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest() == want


def read_sources(recipe_dir: Path) -> list[dict]:
    rows = []
    with open(recipe_dir / "sources.tsv", encoding="utf-8") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            rows.append(dict(zip(header, line.rstrip("\n").split("\t"))))
    return rows


def build(downloads: Path, recipe_dir: Path, data_root: Path) -> None:
    rows = read_sources(recipe_dir)
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    aux_dir = data_root / "samples" / DATASET_ID / AUX_ID
    idx_dir = data_root / "index" / DATASET_ID
    flt_dir = data_root / "filtered" / DATASET_ID
    for d in (out_dir, aux_dir, idx_dir, flt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in list(out_dir.glob("*.u16")) + list(aux_dir.glob("*.u8")):
        old.unlink()
    index, total_bytes, aux_bytes = [], 0, 0
    per_day = []
    for r in rows:
        day, version, path = r["day"], r["version"], r["file_path"]
        f = downloads / "days" / os.path.basename(path)
        raw = f.read_bytes()
        if len(raw) != int(r["size_bytes"]):
            raise SystemExit(f"{day}: local size {len(raw)} != pinned {r['size_bytes']}")
        try:
            payload, aux, st = decode_day(raw, day, version)
        except (cdf3.CDFError, struct.error, KeyError, ValueError) as exc:
            raise SystemExit(f"{day}: decode failed: {exc}")
        sample = out_dir / f"{day}.u16"
        sample.write_bytes(payload)
        aux_sample = aux_dir / f"{day}.u8"
        aux_sample.write_bytes(aux)
        common = {"dataset_id": DATASET_ID, "endianness": "little", "day": day,
                  "source_file": path, "source_version": version}
        row = dict(common, series_id=SERIES_ID, sample_path=sample.relative_to(data_root).as_posix(),
                   numeric_kind="uint", bit_width=16, element_size_bytes=2,
                   sample_size_bytes=len(payload), value_count=st["values"],
                   sha256=hashlib.sha256(payload).hexdigest())
        row.update({k: v for k, v in st.items() if k != "values"})
        index.append(row)
        index.append(dict(common, series_id=AUX_ID, sample_path=aux_sample.relative_to(data_root).as_posix(),
                          numeric_kind="uint", bit_width=8, element_size_bytes=1,
                          sample_size_bytes=len(aux), value_count=len(aux),
                          sha256=hashlib.sha256(aux).hexdigest()))
        total_bytes += len(payload)
        aux_bytes += len(aux)
        per_day.append({"day": day, "h_blocks": st["h_blocks"], "missing_minutes": st["missing_minutes"],
                        "max": st["max"], "zero_share": round(st["zero_count"] / st["values"], 4),
                        "dts1_blocks": st["dynamic_threshold_state_counts"].get("1", 0)})
        print(f"{day}: {st['values']} values max {st['max']} zeros {st['zero_count']} distinct {st['distinct']} "
              f"dts {st['dynamic_threshold_state_counts']}")
    with open(idx_dir / "samples.jsonl", "w", encoding="utf-8") as fh:
        for row in index:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    n = len(per_day)
    stats = {
        "pinned_days": len(rows),
        "samples": n,
        "primary_total_values": total_bytes // 2,
        "primary_total_bytes": total_bytes,
        "aux_total_bytes": aux_bytes,
        "days_with_gaps": sum(1 for d in per_day if d["missing_minutes"]),
        "h_blocks_total": sum(d["h_blocks"] for d in per_day),
        "days_max_ge_256": sum(1 for d in per_day if d["max"] >= 256),
        "days_zero_share_ge_0.8": sum(1 for d in per_day if d["zero_share"] >= 0.8),
        "days_with_dynamic_threshold_state_1": sum(1 for d in per_day if d["dts1_blocks"]),
        "per_day": per_day,
    }
    (flt_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=1) + "\n")
    print(json.dumps({k: v for k, v in stats.items() if k != "per_day"}))
    if n != len(rows):
        raise SystemExit("not every pinned day produced a sample")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check-license"); p.add_argument("file")
    p = sub.add_parser("check-spase"); p.add_argument("file")
    p = sub.add_parser("md5"); p.add_argument("file"); p.add_argument("hex")
    p = sub.add_parser("validate"); p.add_argument("--file", required=True); p.add_argument("--day", required=True)
    p.add_argument("--version", required=True)
    p = sub.add_parser("build"); p.add_argument("--downloads", required=True, type=Path)
    p.add_argument("--recipe-dir", required=True, type=Path); p.add_argument("--data-root", required=True, type=Path)
    a = ap.parse_args()
    if a.cmd == "check-license":
        text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", Path(a.file).read_text(errors="replace")))
        if LICENSE_SENTENCE not in text:
            raise SystemExit("license page no longer carries the CC0 sentence for NASA-led missions")
        print("license ok: NASA-led mission data are CC0")
    elif a.cmd == "check-spase":
        text = Path(a.file).read_text(errors="replace")
        if "IMAP" not in text or "spdx.org/licenses/CC0-1.0" not in text:
            raise SystemExit("SPASE IMAP record no longer lists CC0-1.0")
        print("spase ok: IMAP record lists CC0-1.0")
    elif a.cmd == "md5":
        sys.exit(0 if md5_ok(a.file, a.hex) else 1)
    elif a.cmd == "validate":
        try:
            _payload, _aux, st = decode_day(Path(a.file).read_bytes(), a.day, a.version)
        except (cdf3.CDFError, struct.error, KeyError, ValueError) as exc:
            print(f"{a.day}: INVALID: {exc}", file=sys.stderr)
            sys.exit(1)
        print(f"{a.day}: ok {st['h_blocks']} blocks ({st['records']} records, {st['missing_minutes']} missing min), "
              f"{st['values']} values, max {st['max']}, dts {st['dynamic_threshold_state_counts']}")
    else:
        build(a.downloads, a.recipe_dir, a.data_root)


if __name__ == "__main__":
    main()
