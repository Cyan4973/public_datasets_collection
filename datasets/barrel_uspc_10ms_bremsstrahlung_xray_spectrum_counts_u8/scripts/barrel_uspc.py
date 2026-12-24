#!/usr/bin/env python3
"""BARREL campaign-4 Level-2 USPC (10 ms spectra) -> raw uint8 Counts samples.

Subcommands:
  check-license DIR     validate the 8 DataCite records + NASA license page
  s3-etag FILE ETAG     check a local file against an S3 ETag (single-part MD5,
                        or multipart MD5-of-MD5s over 8 MiB parts "<md5>-<N>")
  validate --file F --payload P --date D --records N
                        structural CDF check + full Counts decode of one file
  build                 emit samples, index and ingest stats

One sample = the zVariable 'Counts' (CDF_UINT1 [30] per 10 ms record) of one
payload-day CDF, kept records in stored order, 30 channel bytes per record,
values unchanged.  Record policy (identical in verify_samples.py): a record is
dropped when EPOCH equals its FILLVAL (epoch_fill), when any of its 30 Counts
equals the Counts FILLVAL 255 (counts_fill), or when any Counts value lies
above VALIDMAX 100 without being 255 (counts_above_validmax); first matching
reason in that order wins.  A day yields no sample when fewer than
MIN_KEPT_RECORDS records survive or the kept stream is degenerate (see
degenerate_reason).  Nothing is substituted, sorted or interpolated.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import struct
import sys
from collections import Counter
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import cdf3  # noqa: E402

DATASET_ID = "barrel_uspc_10ms_bremsstrahlung_xray_spectrum_counts_u8"
SERIES_ID = "uspc_xray_counts_u8"
NCH = 30
COUNTS_FILL = 255
COUNTS_VALIDMAX = 100
EPOCH_FILL = -9223372036854775808
MIN_KEPT_RECORDS = 1000
HALF_ACCUM_NS = 5000000
PAYLOADS = ("4a", "4b", "4c", "4d", "4e", "4f", "4g", "4h")
DOIS = {
    "4a": "10.48322/qqaw-g498", "4b": "10.48322/x1vj-7e22", "4c": "10.48322/0exd-5863",
    "4d": "10.48322/te8x-0295", "4e": "10.48322/3azn-hd29", "4f": "10.48322/d1b9-1265",
    "4g": "10.48322/evdm-e082", "4h": "10.48322/np9h-zy23",
}
NASA_CC0_SENTENCE = ("Unless the data file is marked with a restrictive notice or license, data that is "
                     "provided from a NASA-led mission including observations, engineering, calibration, "
                     "and auxiliary data are licensed as")
REASONS = ("epoch_fill", "counts_fill", "counts_above_validmax")


class RecipeError(Exception):
    pass


# ---------------------------------------------------------------- license
def check_license(lic_dir: Path) -> None:
    for p in PAYLOADS:
        doi = DOIS[p]
        path = lic_dir / f"datacite_{doi.split('/')[1]}.json"
        try:
            attrs = json.loads(path.read_text(encoding="utf-8"))["data"]["attributes"]
        except (OSError, ValueError, KeyError) as exc:
            raise RecipeError(f"{path.name}: not a DataCite record ({exc})") from exc
        if attrs.get("doi", "").lower() != doi:
            raise RecipeError(f"{path.name}: DOI {attrs.get('doi')} != {doi}")
        title = attrs["titles"][0]["title"]
        want = f"BARREL {p.upper()} X-ray Spectrometer (USPC)"
        if not title.startswith(want) or "10 ms" not in title:
            raise RecipeError(f"{path.name}: unexpected title {title!r}")
        rights = attrs.get("rightsList") or []
        if not any((r.get("rightsIdentifier") or "").lower() == "cc0-1.0" for r in rights):
            raise RecipeError(f"{path.name}: rightsList has no cc0-1.0 entry: {rights}")
        print(f"license ok: {doi} {title[:60]}... rights=CC0-1.0")
    page = (lic_dir / "nasa_science_data_license.html").read_text(encoding="utf-8", errors="replace")
    if NASA_CC0_SENTENCE not in re.sub(r"\s+", " ", page) or "Creative Commons Zero" not in page:
        raise RecipeError("NASA Science Data license page lost the CC0 sentence for NASA-led missions")
    print("license ok: NASA Science Data license page (CC0 for NASA-led missions)")


def s3_etag_ok(path: Path, etag: str) -> bool:
    etag = etag.strip('"')
    if "-" not in etag:
        h = hashlib.md5()
        with open(path, "rb") as fh:
            for blk in iter(lambda: fh.read(1 << 22), b""):
                h.update(blk)
        return h.hexdigest() == etag
    want, parts = etag.split("-")
    digests = b""
    n = 0
    with open(path, "rb") as fh:
        for blk in iter(lambda: fh.read(8 * 1024 * 1024), b""):
            digests += hashlib.md5(blk).digest()
            n += 1
    return n == int(parts) and hashlib.md5(digests).hexdigest() == want


# ---------------------------------------------------------------- decode
def _gattr(cdf: cdf3.CDF, name: str) -> str:
    vals = cdf.global_attributes.get(name)
    if not vals or not isinstance(vals[0], str):
        raise RecipeError(f"global attribute {name} missing")
    return vals[0]


def structural_check(cdf: cdf3.CDF, payload: str, date: str, records: int) -> None:
    P = payload.upper()
    expect = {
        "Logical_source": f"bar_{P}_l2_uspc",
        "Logical_file_id": f"bar_{P}_l2_uspc_{date}_V10",
        "Source_name": f"bar_{P}",
        "Data_version": "10",
        "Mission_group": "BARREL",
        "Time_resolution": "10ms",
        "Descriptor": "USPC>Ulta Fast Spectra",
        "Data_type": "l2>Level-2",
    }
    for key, want in expect.items():
        got = _gattr(cdf, key)
        if got != want:
            raise RecipeError(f"global {key} = {got!r}, expected {want!r}")
    if "publicly available" not in _gattr(cdf, "Rules_of_use"):
        raise RecipeError("Rules_of_use no longer states public availability")
    if "Each record is a 10ms accumulation" not in _gattr(cdf, "TEXT"):
        raise RecipeError("TEXT no longer describes 10 ms records")
    if not cdf.row_major:
        raise RecipeError("CDF is not row-major")
    v = cdf.variables.get("Counts")
    if v is None:
        raise RecipeError("no zVariable Counts")
    if v.data_type != 11 or v.dims != [NCH] or v.dim_varys != [-1] or v.num_elems != 1:
        raise RecipeError(f"Counts layout dt={v.data_type} dims={v.dims} varys={v.dim_varys} n={v.num_elems}")
    if not v.record_varies or v.sparse_records != 0:
        raise RecipeError(f"Counts flags={v.flags} sparse={v.sparse_records}")
    if not v.compressed:
        raise RecipeError("Counts is not compressed (expected per-variable GZIP)")
    cdf._variable_cpr(v)  # raises unless the CPR compression type is GZIP (5)
    a = v.attributes
    if (a.get("FILLVAL"), a.get("VALIDMIN"), a.get("VALIDMAX")) != (COUNTS_FILL, 0, COUNTS_VALIDMAX):
        raise RecipeError(f"Counts FILLVAL/VALIDMIN/VALIDMAX = {a.get('FILLVAL')}/{a.get('VALIDMIN')}/{a.get('VALIDMAX')}")
    if a.get("DEPEND_0") != "EPOCH" or a.get("DEPEND_1") != "energy" or a.get("UNITS") != "counts/(channel-10ms)":
        raise RecipeError("Counts DEPEND_0/DEPEND_1/UNITS changed")
    if v.max_rec + 1 != records:
        raise RecipeError(f"Counts has {v.max_rec + 1} records, pinned {records}")
    e = cdf.variables.get("EPOCH")
    if e is None or e.data_type != 33 or e.dims or e.max_rec != v.max_rec or e.sparse_records:
        raise RecipeError("EPOCH missing or not CDF_TIME_TT2000 with the Counts record count")
    if e.attributes.get("FILLVAL") != EPOCH_FILL:
        raise RecipeError("EPOCH FILLVAL changed")
    en = cdf.variables.get("energy")
    if en is None or en.data_type != 12 or en.dims != [NCH] or en.max_rec != v.max_rec:
        raise RecipeError("energy support variable missing or changed")
    h = cdf.variables.get("HalfAccumTime")
    if h is None or cdf.read_values("HalfAccumTime")[0] != (HALF_ACCUM_NS,):
        raise RecipeError("HalfAccumTime is not 5,000,000 ns (10 ms accumulation)")


def histogram(buf: bytes) -> Counter:
    """Exact byte histogram: count small values directly, the rest via translate."""
    hist = Counter()
    small = bytes(range(32))
    for value in range(32):
        n = buf.count(bytes([value]))
        if n:
            hist[value] = n
    hist.update(buf.translate(None, small))
    return hist


def record_drops(counts: bytes, epochs: tuple) -> dict[int, str]:
    """Return {record index: reason} for every dropped record."""
    nrec = len(counts) // NCH
    drops: dict[int, str] = {}
    for r, t in enumerate(epochs):
        if t == EPOCH_FILL:
            drops[r] = "epoch_fill"
    bad = counts.translate(None, bytes(range(COUNTS_VALIDMAX + 1)))
    if bad:
        for value in set(bad):
            reason = "counts_fill" if value == COUNTS_FILL else "counts_above_validmax"
            pos = counts.find(bytes([value]))
            while pos >= 0:
                r = pos // NCH
                prev = drops.get(r)
                if prev is None or REASONS.index(reason) < REASONS.index(prev):
                    drops[r] = reason
                pos = counts.find(bytes([value]), pos + 1)
    assert all(0 <= r < nrec for r in drops)
    return drops


def degenerate_reason(payload: bytes, hist: Counter) -> str | None:
    n = len(payload)
    if n < MIN_KEPT_RECORDS * NCH:
        return "too_few_records"
    if len(hist) < 3:
        return "fewer_than_3_distinct_values"
    if max(hist) < 3:
        return "max_below_3"
    if max(hist.values()) > 0.99 * n:
        return "one_value_over_99pct"
    return None


def decode_file(raw: bytes, payload: str, date: str, records: int) -> tuple[bytes | None, dict]:
    cdf = cdf3.CDF(raw)
    structural_check(cdf, payload, date, records)
    counts, cstats = cdf.read_records("Counts")
    if len(counts) != records * NCH:
        raise RecipeError(f"Counts decoded to {len(counts)} bytes, expected {records * NCH}")
    epochs, _ = cdf.read_values("EPOCH")
    if len(epochs) != records:
        raise RecipeError("EPOCH record count mismatch")
    drops = record_drops(counts, epochs)
    if drops:
        keep = [counts[r * NCH:(r + 1) * NCH] for r in range(records) if r not in drops]
        out = b"".join(keep)
    else:
        out = counts
    hist = histogram(out)
    nonincreasing = sum(1 for a, b in zip(epochs, epochs[1:]) if b <= a)
    stats = {
        "records_in_file": records,
        "records_kept": len(out) // NCH,
        "records_dropped": {k: sum(1 for v in drops.values() if v == k) for k in REASONS},
        "cvvr_blocks": cstats["cvvr_blocks"],
        "vvr_blocks": cstats["vvr_blocks"],
        "gzip_params": cstats["gzip_params"],
        "epoch_first_tt2000_ns": epochs[0],
        "epoch_last_tt2000_ns": epochs[-1],
        "epoch_nonincreasing_steps": nonincreasing,
    }
    reason = degenerate_reason(out, hist)
    stats["day_drop_reason"] = reason
    if reason:
        return None, stats
    stats.update(value_stats(out, hist))
    return out, stats


def value_stats(payload: bytes, hist: Counter) -> dict:
    n = len(payload)
    return {
        "min": min(hist),
        "max": max(hist),
        "distinct_values": len(hist),
        "zero_fraction": round(hist.get(0, 0) / n, 6),
        "top_value_fraction": round(max(hist.values()) / n, 6),
        "mean": round(sum(k * v for k, v in hist.items()) / n, 6),
        "histogram": {str(k): hist[k] for k in sorted(hist)},
    }


# ---------------------------------------------------------------- build
def read_sources(recipe_dir: Path) -> list[dict]:
    lines = (recipe_dir / "sources.tsv").read_text().splitlines()
    head = lines[0].split("\t")
    rows = [dict(zip(head, ln.split("\t"))) for ln in lines[1:] if ln.strip()]
    for r in rows:
        r["size_bytes"] = int(r["size_bytes"])
        r["counts_records"] = int(r["counts_records"])
    return rows


def build(downloads: Path, recipe_dir: Path, data_root: Path) -> None:
    rows = read_sources(recipe_dir)
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    idx_dir = data_root / "index" / DATASET_ID
    flt_dir = data_root / "filtered" / DATASET_ID
    for d in (sample_dir, idx_dir, flt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in sample_dir.glob("*.u8"):
        old.unlink()
    sha_lines = (downloads / "meta" / "sha256.tsv").read_text().split("\n")
    sha = {ln.split()[1]: ln.split()[0] for ln in sha_lines if ln.strip()}
    index, per_file = [], []
    for r in rows:
        fname = r["key"].rsplit("/", 1)[1]
        path = downloads / "cdf" / fname
        if path.stat().st_size != r["size_bytes"]:
            raise RecipeError(f"{fname}: size differs from the pinned size")
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != sha.get(fname):
            raise RecipeError(f"{fname}: SHA-256 differs from download-time meta/sha256.tsv")
        out, st = decode_file(raw, r["payload"], r["date"], r["counts_records"])
        del raw
        st.update({"payload": r["payload"], "date": r["date"], "source_file": fname})
        per_file.append(st)
        if out is None:
            print(f"{fname}: day dropped ({st['day_drop_reason']})")
            continue
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/bar_{r['payload']}_{r['date']}.u8"
        (data_root / rel).write_bytes(out)
        row = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
            "element_size_bytes": 1, "sample_size_bytes": len(out), "value_count": len(out),
            "records": len(out) // NCH, "channels_per_record": NCH,
            "payload": r["payload"], "date": r["date"], "source_file": fname,
            "source_url": f"https://cdaweb.gsfc.nasa.gov/sp_phys/data/barrel/l2/{r['payload']}/uspc/{fname}",
            "source_sha256": sha[fname], "sample_sha256": hashlib.sha256(out).hexdigest(),
        }
        for k in ("records_in_file", "records_dropped", "min", "max", "distinct_values", "zero_fraction",
                  "top_value_fraction", "mean", "histogram", "epoch_first_tt2000_ns", "epoch_last_tt2000_ns",
                  "epoch_nonincreasing_steps"):
            row[k] = st[k]
        index.append(row)
        print(f"{fname}: {row['records']} records -> {len(out)} bytes, zeros {st['zero_fraction']:.4f}, "
              f"max {st['max']}, mean {st['mean']:.4f}, drops {st['records_dropped']}")
    with open(idx_dir / "samples.jsonl", "w", encoding="utf-8") as fh:
        for row in index:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    total = sum(r["sample_size_bytes"] for r in index)
    summary = {
        "dataset_id": DATASET_ID, "files": len(rows), "samples": len(index), "total_bytes": total,
        "records_dropped": {k: sum(s["records_dropped"][k] for s in per_file) for k in REASONS},
        "day_drops": {s["source_file"]: s["day_drop_reason"] for s in per_file if s["day_drop_reason"]},
        "files_over_80pct_zero": [s["source_file"] for s in per_file if s.get("zero_fraction", 0) >= 0.8],
        "per_file": per_file,
    }
    (flt_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=1) + "\n")
    print(f"build: {len(index)} samples, {total} bytes; record drops {summary['records_dropped']}; "
          f"day drops {summary['day_drops']}; files >= 80% zeros {summary['files_over_80pct_zero']}")
    if total > 1_000_000_000:
        raise RecipeError("primary output exceeds 1,000,000,000 bytes")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check-license").add_argument("dir", type=Path)
    e = sub.add_parser("s3-etag")
    e.add_argument("path", type=Path)
    e.add_argument("etag")
    v = sub.add_parser("validate")
    v.add_argument("--file", type=Path, required=True)
    v.add_argument("--payload", required=True)
    v.add_argument("--date", required=True)
    v.add_argument("--records", type=int, required=True)
    b = sub.add_parser("build")
    for name in ("--downloads", "--recipe-dir", "--data-root"):
        b.add_argument(name, type=Path, required=True)
    a = ap.parse_args()
    try:
        if a.cmd == "check-license":
            check_license(a.dir)
        elif a.cmd == "s3-etag":
            if not s3_etag_ok(a.path, a.etag):
                print(f"ETag mismatch for {a.path}", file=sys.stderr)
                sys.exit(1)
        elif a.cmd == "validate":
            out, st = decode_file(a.file.read_bytes(), a.payload, a.date, a.records)
            print(f"valid: {a.file.name} records={st['records_in_file']} kept={st['records_kept']} "
                  f"drops={st['records_dropped']} day_drop={st['day_drop_reason']} "
                  f"cvvr={st['cvvr_blocks']} vvr={st['vvr_blocks']}")
        else:
            build(a.downloads, a.recipe_dir, a.data_root)
    except (RecipeError, cdf3.CDFError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
