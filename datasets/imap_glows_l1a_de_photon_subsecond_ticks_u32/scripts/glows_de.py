#!/usr/bin/env python3
"""IMAP GLOWS L1A direct events -> per-pointing uint32 photon sub-second ticks.

Subcommands (pure standard library):

* ``check-license FILE``   NASA Science Data license page must carry the CC0
  sentence for NASA-led mission data.
* ``check-spase FILE``     SPASE IMAP record must name IMAP and CC0-1.0.
* ``check-query FILE SOURCES``  the SDC query JSON must list every pinned
  file_path with ``released: true`` (and the same version / repointing).
* ``md5 FILE HEX``         exit 0 iff MD5(FILE) == HEX (S3 single-part ETag).
* ``validate --file F --repointing N --day D --version V``  structural +
  pointing-policy check; exit 0 = a sample will be emitted, 2 = valid file
  whose pointing the policy drops, 1 = invalid file.
* ``build``                decode every pinned pointing, write samples, the
  index and filtered/<id>/ingest_stats.json.

Decode (see README / manifest): zVariable ``direct_events`` is CDF_DOUBLE
[W, 4] per record (W = per-file maximum events per record), components
(seconds, subseconds, impulse_length, multi_event). One record holds the
direct events of one GLOWS PPS interval: events from the PPS that started at
GLOWS second ``glows_sclk_last_pps`` until the next PPS, in arrival order. The
SDC pads every record to W rows with all-zero rows at the end.

Policy (mirrored independently in verify_samples.py):

* padding = the maximal trailing run of rows whose four components are all 0.0
  (or all FILLVAL 4294967295.0, or all NaN); it is stripped;
* a record is kept iff it has >= 1 event, hv_test_in_progress = 0,
  pulse_test_in_progress = 0, memory_error_detected = 0,
  glows_time_on_pps_valid = 1, no padding-like / NaN / FILLVAL row occurs among
  its events, every event's seconds is P or P + 1 (P = glows_sclk_last_pps of
  the record), and (seconds, subseconds) never decreases inside the record;
  otherwise the whole record is dropped and counted by reason;
* in kept records every subseconds value must be an integer 0 <= v < 2,000,000
  (fatal otherwise);
* a pointing yields a sample iff >= 90% of its records are kept and >= 100,000
  events remain.

The sample is the subseconds component of every event of every kept record, in
stored (record, row) order, never sorted or deduplicated, written as
little-endian uint32.
"""
from __future__ import annotations

import argparse
import array
import hashlib
import json
import math
import os
import re
import struct
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import cdf3  # noqa: E402

DATASET_ID = "imap_glows_l1a_de_photon_subsecond_ticks_u32"
SERIES_ID = "photon_subsecond_ticks_u32"
TICKS_PER_SECOND = 2_000_000
FILLVAL = 4294967295.0
MAX_W = 50000                 # VALIDMAX of within_the_second
MIN_KEPT_FRACTION = 0.90
MIN_EVENTS = 100_000
FLAG_VARS_ZERO = ("hv_test_in_progress", "pulse_test_in_progress", "memory_error_detected")
FLAG_VARS_ONE = ("glows_time_on_pps_valid",)
DROP_REASONS = ("empty", "test_or_invalid_flag", "fill_inside_events", "seconds_outside_pps_window",
                "unsorted_events")
EXPECTED_GLOBALS = {
    "Logical_source": "imap_glows_l1a_de",
    "Data_type": "L1A_de>Level-1A direct event",
    "Mission_group": "IMAP",
    "Project": "STP>Solar Terrestrial Probes",
    "Descriptor": "GLOWS>GLObal Solar Wind Structure",
}
RULES_OF_USE = ("All IMAP data products are publicly released and citable for use in publications. "
                "Please consult the IMAP team publications and personnel for further details on "
                "production, processing, and usage of these data.")
ACKNOWLEDGEMENT = ("Users should acknowledge the sources of data used in all publications, presentations, "
                   "and reports using an appropriate DOI. Appropriate acknowledgement to institutions, "
                   "personnel, and funding agencies should be given, including acknowledging the IMAP "
                   "Mission Principal Investigator, Prof. David J. McComas of Princeton University "
                   "(Contract #80GSFC19C0027). IMAP Rules-of-the-Road for data usage can be found in the "
                   "IMAP CMAD.")
LICENSE_SENTENCE = ("Unless the data file is marked with a restrictive notice or license, data that is "
                    "provided from a NASA-led mission including observations, engineering, calibration, "
                    "and auxiliary data are licensed as Creative Commons Zero")


class PointingRejected(Exception):
    def __init__(self, reason: str, detail: str = "", stats: dict | None = None):
        super().__init__(f"{reason}: {detail}")
        self.reason = reason
        self.stats = stats or {}


def logical_file_id(repointing: str, day: str, version: str) -> str:
    return f"imap_glows_l1a_de_{day}-repoint{repointing}_{version}"


def structural_check(cdf: cdf3.CDF, repointing: str, day: str, version: str) -> int:
    """Validate the file against the pinned layout; return W."""
    if cdf.container.get("whole_file_compression"):
        raise cdf3.CDFError("unexpected whole-file compression")
    if cdf.byte_order != "<" or not cdf.row_major:
        raise cdf3.CDFError(f"expected little-endian row-major CDF (encoding {cdf.encoding})")
    g = cdf.global_attributes
    for key, want in EXPECTED_GLOBALS.items():
        if g.get(key) != [want]:
            raise cdf3.CDFError(f"global {key}={g.get(key)!r}, expected {want!r}")
    lfid = logical_file_id(repointing, day, version)
    if g.get("Logical_file_id") != [lfid]:
        raise cdf3.CDFError(f"Logical_file_id {g.get('Logical_file_id')!r} != {lfid}")
    if g.get("Start_date") != [day] or g.get("Data_version") != [version[1:]] \
            or g.get("Repointing") != [f"repoint{repointing}"]:
        raise cdf3.CDFError("Start_date / Data_version / Repointing do not match the pinned file")
    if g.get("Rules_of_use") != [RULES_OF_USE]:
        raise cdf3.CDFError(f"Rules_of_use changed: {g.get('Rules_of_use')!r}")
    if g.get("Acknowledgement") != [ACKNOWLEDGEMENT]:
        raise cdf3.CDFError(f"Acknowledgement changed: {g.get('Acknowledgement')!r}")
    v = cdf.variables
    need = ("epoch", "direct_events", "glows_sclk_last_pps") + FLAG_VARS_ZERO + FLAG_VARS_ONE
    for name in need:
        if name not in v:
            raise cdf3.CDFError(f"variable {name} missing")
    de = v["direct_events"]
    if de.data_type != 45 or len(de.dims) != 2 or de.dims[1] != 4 or not 1 <= de.dims[0] <= MAX_W \
            or de.dim_varys != [-1, -1] or not de.compressed or not de.record_varies or de.num_elems != 1:
        raise cdf3.CDFError(f"direct_events layout changed: type {de.data_type} dims {de.dims}")
    att = de.attributes
    if att.get("DEPEND_0") != "epoch" or att.get("DEPEND_1") != "within_the_second" \
            or att.get("DEPEND_2") != "direct_event_components" or att.get("FILLVAL") != FILLVAL:
        raise cdf3.CDFError("direct_events DEPEND_* / FILLVAL changed")
    if v["epoch"].data_type != 33 or v["epoch"].dims:
        raise cdf3.CDFError("epoch is not a scalar CDF_TIME_TT2000")
    if v["glows_sclk_last_pps"].data_type != 45 or v["glows_sclk_last_pps"].dims:
        raise cdf3.CDFError("glows_sclk_last_pps is not a scalar CDF_DOUBLE")
    for name in FLAG_VARS_ZERO + FLAG_VARS_ONE:
        if v[name].data_type != 11 or v[name].dims:
            raise cdf3.CDFError(f"{name} is not a scalar CDF_UINT1")
    for name in need:
        if v[name].max_rec != de.max_rec or not v[name].record_varies:
            raise cdf3.CDFError(f"record count of {name} differs from direct_events")
    if de.max_rec < 0:
        raise cdf3.CDFError("no records")
    return de.dims[0]


def iter_record_blocks(cdf: cdf3.CDF, name: str):
    """Yield (first_record, raw bytes of records first..last) one leaf block at a
    time (bounded memory), enforcing contiguity 0..MaxRec like cdf3.read_records."""
    var = cdf.variables[name]
    if var.sparse_records:
        raise cdf3.CDFError(f"variable {name}: sparse records unsupported")
    if var.compressed:
        cdf._variable_cpr(var)
    rec_bytes = var.record_bytes
    expected = 0
    for first, last, offset in cdf._leaf_blocks(var.vxr_head, var):
        if first != expected or last < first:
            raise cdf3.CDFError(f"variable {name}: block {first}..{last} breaks contiguity at {expected}")
        want = (last - first + 1) * rec_bytes
        size, rtype = cdf._record(offset, (cdf3.VVR, cdf3.CVVR))
        if rtype == cdf3.CVVR:
            if not var.compressed:
                raise cdf3.CDFError(f"variable {name}: CVVR in an uncompressed variable")
            (csize,) = struct.unpack_from(">q", cdf.image, offset + 16)
            if 24 + csize > size:
                raise cdf3.CDFError(f"variable {name}: CVVR at {offset} overruns its record")
            data = cdf3._gunzip_exact(cdf.image[offset + 24 : offset + 24 + csize], want, f"{name}@{offset}")
        else:
            if size - 12 < want:
                raise cdf3.CDFError(f"variable {name}: VVR at {offset} too short")
            data = cdf.image[offset + 12 : offset + 12 + want]
        yield first, data
        expected = last + 1
    if expected != var.max_rec + 1:
        raise cdf3.CDFError(f"variable {name}: blocks cover {expected} records, MaxRec+1 is {var.max_rec + 1}")


def _is_pad(a: float, b: float, c: float, d: float) -> bool:
    if a == 0.0 and b == 0.0 and c == 0.0 and d == 0.0:
        return True
    if a == FILLVAL and b == FILLVAL and c == FILLVAL and d == FILLVAL:
        return True
    return a != a and b != b and c != c and d != d


def _has_fill(a: float, b: float, c: float, d: float) -> bool:
    return (a != a or b != b or c != c or d != d or a == FILLVAL or b == FILLVAL or c == FILLVAL or d == FILLVAL
            or _is_pad(a, b, c, d))


def decode_pointing(raw: bytes, repointing: str, day: str, version: str) -> tuple[bytes, dict]:
    """Return (little-endian uint32 payload, stats) or raise PointingRejected / CDFError."""
    cdf = cdf3.CDF(raw)
    W = structural_check(cdf, repointing, day, version)
    nrec = cdf.variables["direct_events"].max_rec + 1
    pps, _ = cdf.read_values("glows_sclk_last_pps")
    flags_zero = [cdf.read_values(n)[0] for n in FLAG_VARS_ZERO]
    flags_one = [cdf.read_values(n)[0] for n in FLAG_VARS_ONE]
    epochs, _ = cdf.read_values("epoch")
    out = array.array("I")
    drops = dict.fromkeys(DROP_REASONS, 0)
    dropped_events = 0
    kept = 0
    blocks = 0
    per = 4 * W
    for first, data in iter_record_blocks(cdf, "direct_events"):
        blocks += 1
        blk = array.array("d")
        blk.frombytes(data)
        if sys.byteorder != "little":
            blk.byteswap()
        for k in range(len(blk) // per):
            r = first + k
            base = k * per
            n = W
            while n > 0 and _is_pad(blk[base + 4 * n - 4], blk[base + 4 * n - 3],
                                    blk[base + 4 * n - 2], blk[base + 4 * n - 1]):
                n -= 1
            if n == 0:
                drops["empty"] += 1
                continue
            if any(f[r] != 0 for f in flags_zero) or any(f[r] != 1 for f in flags_one):
                drops["test_or_invalid_flag"] += 1
                dropped_events += n
                continue
            P = pps[r]
            reason = None
            prev_s = prev_ss = -1.0
            for i in range(base, base + 4 * n, 4):
                s, ss, c, d = blk[i], blk[i + 1], blk[i + 2], blk[i + 3]
                if _has_fill(s, ss, c, d):
                    reason = "fill_inside_events"
                    break
                if not (s == P or s == P + 1):
                    reason = "seconds_outside_pps_window"
                    break
                if s < prev_s or (s == prev_s and ss < prev_ss):
                    reason = "unsorted_events"
                    break
                prev_s, prev_ss = s, ss
            if reason is None and not float(P).is_integer():
                reason = "seconds_outside_pps_window"
            if reason:
                drops[reason] += 1
                dropped_events += n
                continue
            subs = blk[base + 1 : base + 4 * n : 4]
            for ss in subs:
                if not (0.0 <= ss < TICKS_PER_SECOND) or not ss.is_integer():
                    raise cdf3.CDFError(f"record {r}: subseconds {ss!r} not an integer in [0, 2e6)")
            out.extend(int(x) for x in subs)
            kept += 1
    n_ev = len(out)
    st = {
        "records": nrec,
        "max_events_per_record": W,
        "kept_records": kept,
        "dropped_records": drops,
        "dropped_events": dropped_events,
        "events": n_ev,
        "cvvr_blocks": blocks,
        "first_epoch_tt2000": epochs[0],
        "last_epoch_tt2000": epochs[-1],
    }
    if kept < MIN_KEPT_FRACTION * nrec:
        raise PointingRejected("low_valid_record_fraction", f"{kept}/{nrec} records kept", st)
    if n_ev < MIN_EVENTS:
        raise PointingRejected("too_few_events", f"{n_ev} events", st)
    st.update(value_stats(out))
    if sys.byteorder != "little":
        out.byteswap()
    return out.tobytes(), st


def value_stats(vals) -> dict:
    resets = sum(1 for a, b in zip(vals, vals[1:]) if b < a) if len(vals) > 1 else 0
    return {
        "min": min(vals),
        "max": max(vals),
        "distinct": len(set(vals)),
        "zero_count": vals.count(0),
        "decrease_count": resets,
    }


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


def check_query(query_json: Path, recipe_dir: Path) -> None:
    rows = json.loads(query_json.read_text(encoding="utf-8"))
    if not isinstance(rows, list) or not rows:
        raise SystemExit("query result is not a non-empty JSON list")
    listed = {r.get("file_path"): r for r in rows if isinstance(r, dict)}
    newer = 0
    for s in read_sources(recipe_dir):
        r = listed.get(s["file_path"])
        if r is None:
            raise SystemExit(f"pinned file no longer listed by the SDC: {s['file_path']}")
        if r.get("released") is not True or r.get("version") != s["version"] \
                or int(r.get("repointing", -1)) != int(s["repointing"]) or r.get("start_date") != s["start_date"]:
            raise SystemExit(f"pinned file not released / metadata changed: {r}")
        for o in rows:
            if o.get("repointing") == r["repointing"] and o.get("major_version") == r["major_version"] \
                    and int(o.get("minor_version", 0)) > int(r["minor_version"]):
                newer += 1
                break
    print(f"query ok: all pinned files listed with released=true; {newer} pointing(s) have a newer minor version"
          " (pinned versions are kept)")


def build(downloads: Path, recipe_dir: Path, data_root: Path) -> None:
    rows = read_sources(recipe_dir)
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    idx_dir = data_root / "index" / DATASET_ID
    flt_dir = data_root / "filtered" / DATASET_ID
    for d in (out_dir, idx_dir, flt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.u32"):
        old.unlink()
    index, drops, per_pointing, total_bytes = [], [], [], 0
    for r in rows:
        rp, day, version, path = r["repointing"], r["start_date"], r["version"], r["file_path"]
        f = downloads / "pointings" / os.path.basename(path)
        raw = f.read_bytes()
        if len(raw) != int(r["size_bytes"]):
            raise SystemExit(f"{rp}: local size {len(raw)} != pinned {r['size_bytes']}")
        try:
            payload, st = decode_pointing(raw, rp, day, version)
        except PointingRejected as exc:
            drops.append({"repointing": rp, "start_date": day, "version": version, "reason": exc.reason,
                          "detail": str(exc), "stats": exc.stats})
            print(f"{rp} ({day}): dropped ({exc})")
            continue
        del raw
        name = f"{day}-repoint{rp}.u32"
        sample = out_dir / name
        sample.write_bytes(payload)
        rel = sample.relative_to(data_root).as_posix()
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "uint",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(payload),
            "value_count": st["events"],
            "repointing": rp,
            "start_date": day,
            "source_file": path,
            "source_version": version,
            "sha256": hashlib.sha256(payload).hexdigest(),
        }
        row.update({k: v for k, v in st.items() if k != "events"})
        index.append(row)
        per_pointing.append({"repointing": rp, "records": st["records"], "kept_records": st["kept_records"],
                             "dropped_records": st["dropped_records"], "dropped_events": st["dropped_events"]})
        total_bytes += len(payload)
        print(f"{rp} ({day}): {st['events']} events, {st['kept_records']}/{st['records']} records kept, "
              f"drops {st['dropped_records']}, max {st['max']}, distinct {st['distinct']}")
    with open(idx_dir / "samples.jsonl", "w", encoding="utf-8") as fh:
        for row in index:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    stats = {
        "pinned_pointings": len(rows),
        "samples": len(index),
        "total_values": sum(r["value_count"] for r in index),
        "total_bytes": total_bytes,
        "dropped_pointings": drops,
        "kept_pointings": per_pointing,
    }
    (flt_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=1) + "\n")
    print(json.dumps({k: v for k, v in stats.items() if k not in ("dropped_pointings", "kept_pointings")}),
          f"dropped={len(drops)}")
    if not index:
        raise SystemExit("no samples emitted")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check-license"); p.add_argument("file")
    p = sub.add_parser("check-spase"); p.add_argument("file")
    p = sub.add_parser("check-query"); p.add_argument("file", type=Path); p.add_argument("recipe_dir", type=Path)
    p = sub.add_parser("md5"); p.add_argument("file"); p.add_argument("hex")
    p = sub.add_parser("validate"); p.add_argument("--file", required=True)
    p.add_argument("--repointing", required=True); p.add_argument("--day", required=True)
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
    elif a.cmd == "check-query":
        check_query(a.file, a.recipe_dir)
    elif a.cmd == "md5":
        sys.exit(0 if md5_ok(a.file, a.hex) else 1)
    elif a.cmd == "validate":
        try:
            _payload, st = decode_pointing(Path(a.file).read_bytes(), a.repointing, a.day, a.version)
        except PointingRejected as exc:
            print(f"{a.repointing}: pointing policy drop: {exc}")
            sys.exit(2)
        except (cdf3.CDFError, struct.error, KeyError, ValueError) as exc:
            print(f"{a.repointing}: INVALID: {exc}", file=sys.stderr)
            sys.exit(1)
        print(f"{a.repointing}: ok {st['events']} events {st['kept_records']}/{st['records']} records kept")
    else:
        build(a.downloads, a.recipe_dir, a.data_root)


if __name__ == "__main__":
    main()
