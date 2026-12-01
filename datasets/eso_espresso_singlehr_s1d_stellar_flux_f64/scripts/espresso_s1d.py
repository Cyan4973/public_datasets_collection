#!/usr/bin/env python3
"""Helper for the ESO ESPRESSO singleHR S1D FLUX/ERR float64 recipe.

Pure standard library. Never performs network I/O: discover.sh and download.sh
make every request with curl and call this script only to parse local bytes.

Subcommands
  selftest                        synthetic FITS round trip of the header parser and decoders
  candidates OBSCORE_CSV OUT      filter the TAP result, cluster targets by position, rank products
  header FILE                     validate a FITS prefix; print "OK <data_start> <file_bytes> <procsoft> <pipe_id> <binning>"
                                  or "MORE <bytes>" when the prefix does not contain the extension END card
  check-span FILE                 validate a downloaded FLUX+ERR span (size, not degenerate)
  build / verify                  emit / independently re-derive the little-endian samples
"""
from __future__ import annotations

import argparse
import array
import csv
import hashlib
import json
import math
import os
import re
import struct
import sys
import tempfile
from pathlib import Path

DATASET_ID = "eso_espresso_singlehr_s1d_stellar_flux_f64"
NPIX = 443262
ROW_BYTES = 6 * NPIX * 8 - 2 * NPIX * 4  # 4 D columns + 2 J columns = 17,730,480
COL_BYTES = NPIX * 8
SPAN_OFFSET = COL_BYTES  # FLUX starts after WAVE inside the single table row
SPAN_BYTES = 2 * COL_BYTES  # FLUX followed by ERR, contiguous
BLOCK = 2880
SERIES = (
    ("espresso_s1d_flux_f64", 0, "FLUX"),
    ("espresso_s1d_err_f64", 1, "ERR"),
)
UNIT = "erg.cm**(-2).s**(-1).angstrom**(-1)"
EXPECTED_PROCSOFT = "esotk/0.8.4"
EXPECTED_PIPE = "espdr/2.2.1"
ORIG_RE = re.compile(r"^ES_SOBF_\d+_\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}_HR_[12]x1_U[1-4]\.fits$")
# Quasar targets of the GTO fundamental-physics programme: not stellar spectra.
EXCLUDED_PROPOSAL_PREFIXES = ("1102.A-0852",)
ADP_BEFORE = "ADP.2021-09"  # esotk/0.8.4 (espdr/2.2.1) ingestion batches of April 2021
CLUSTER_ARCSEC = 30.0

assert ROW_BYTES == 17730480


# ----------------------------------------------------------------------------- FITS headers

def _card_value(card: str):
    body = card[10:]
    body = body.strip()
    if body.startswith("'"):
        end = 1
        out = []
        while end < len(body):
            ch = body[end]
            if ch == "'":
                if end + 1 < len(body) and body[end + 1] == "'":
                    out.append("'")
                    end += 2
                    continue
                break
            out.append(ch)
            end += 1
        return "".join(out).rstrip()
    value = body.split("/", 1)[0].strip()
    return value


def parse_header(buf: bytes, start: int):
    """Return (dict, end_of_header_padded) or None when END is not in buf."""
    cards = {}
    pos = start
    while pos + 80 <= len(buf):
        card = buf[pos:pos + 80].decode("ascii", "replace")
        pos += 80
        key = card[:8].rstrip()
        if key == "END":
            return cards, ((pos + BLOCK - 1) // BLOCK) * BLOCK
        if card.startswith("HIERARCH ") and "=" in card:
            hkey, rest = card.split("=", 1)
            cards.setdefault(hkey.strip(), _card_value("=" * 9 + " " + rest))
        elif card[8:10] == "= ":
            cards.setdefault(key, _card_value(card))
    return None


def _num(cards, key):
    try:
        return float(cards[key])
    except (KeyError, ValueError):
        return None


def validate_prefix(buf: bytes):
    """Validate primary + SPECTRUM extension headers. Returns dict or raises ValueError.

    Returns {"need": n} when buf is too short to contain both headers.
    """
    if not buf.startswith(b"SIMPLE  =                    T"):
        raise ValueError("not a FITS primary header")
    got = parse_header(buf, 0)
    if got is None:
        return {"need": len(buf) * 2}
    prim, pend = got
    if prim.get("NAXIS") != "0":
        raise ValueError(f"primary NAXIS {prim.get('NAXIS')!r} != 0")
    got = parse_header(buf, pend)
    if got is None:
        return {"need": max(len(buf) * 2, pend + 4 * BLOCK)}
    ext, data_start = got
    want_prim = {
        "INSTRUME": "ESPRESSO",
        "PRODCATG": "SCIENCE.SPECTRUM",
        "PROCSOFT": EXPECTED_PROCSOFT,
        "HIERARCH ESO PRO REC1 PIPE ID": EXPECTED_PIPE,
        "HIERARCH ESO INS MODE": "SINGLEHR",
        "FLUXCAL": "ABSOLUTE",
    }
    for key, val in want_prim.items():
        if prim.get(key) != val:
            raise ValueError(f"primary {key}={prim.get(key)!r}, expected {val!r}")
    if _num(prim, "SPEC_RES") != 140000.0:
        raise ValueError(f"SPEC_RES {prim.get('SPEC_RES')!r}")
    if not ORIG_RE.match(prim.get("ORIGFILE", "")):
        raise ValueError(f"ORIGFILE {prim.get('ORIGFILE')!r}")
    if abs((_num(prim, "WAVELMIN") or 0) - 377.200274400483) > 1e-9 or abs((_num(prim, "SPEC_BIN") or 0) - 0.000910401878263656) > 1e-15:
        raise ValueError(f"wavelength grid WAVELMIN={prim.get('WAVELMIN')} SPEC_BIN={prim.get('SPEC_BIN')}")
    want_ext = {
        "XTENSION": "BINTABLE",
        "BITPIX": "8",
        "NAXIS": "2",
        "NAXIS1": str(ROW_BYTES),
        "NAXIS2": "1",
        "PCOUNT": "0",
        "GCOUNT": "1",
        "TFIELDS": "6",
        "EXTNAME": "SPECTRUM",
        "TTYPE1": "WAVE", "TFORM1": f"{NPIX}D",
        "TTYPE2": "FLUX", "TFORM2": f"{NPIX}D", "TUNIT2": UNIT,
        "TTYPE3": "ERR", "TFORM3": f"{NPIX}D", "TUNIT3": UNIT,
        "TTYPE4": "SNR", "TFORM4": f"{NPIX}D",
        "TTYPE5": "QUAL", "TFORM5": f"{NPIX}J",
        "TTYPE6": "CONTRIB", "TFORM6": f"{NPIX}J",
        "NELEM": str(NPIX),
    }
    for key, val in want_ext.items():
        if ext.get(key) != val:
            raise ValueError(f"extension {key}={ext.get(key)!r}, expected {val!r}")
    for key in ("TSCAL2", "TZERO2", "TSCAL3", "TZERO3"):
        if key in ext:
            raise ValueError(f"unexpected scaling keyword {key}")
    file_bytes = data_start + ((ROW_BYTES + BLOCK - 1) // BLOCK) * BLOCK
    binning = f"{prim.get('HIERARCH ESO DET BINX')}x{prim.get('HIERARCH ESO DET BINY')}"
    return {
        "data_start": data_start,
        "file_bytes": file_bytes,
        "procsoft": prim["PROCSOFT"],
        "pipe_id": prim["HIERARCH ESO PRO REC1 PIPE ID"],
        "binning": binning,
        "origfile": prim["ORIGFILE"],
        "object": prim.get("OBJECT", ""),
        "prog_id": prim.get("PROG_ID", ""),
    }


# ----------------------------------------------------------------------------- decoding

def decode_struct(be: bytes) -> list[float]:
    """Primary decoder (build): struct big-endian doubles."""
    n = len(be) // 8
    return list(struct.unpack(f">{n}d", be))


def to_le_struct(be: bytes) -> bytes:
    n = len(be) // 8
    return struct.pack(f"<{n}d", *struct.unpack(f">{n}d", be))


def to_le_array(be: bytes) -> bytes:
    """Second decoder (verify): array('d') + byteswap on a little-endian host, or raw
    8-byte reversal when the host is big-endian. Bit patterns (incl. NaN payloads) survive."""
    arr = array.array("d")
    arr.frombytes(be)
    if sys.byteorder == "little":
        arr.byteswap()
        return arr.tobytes()
    out = bytearray(len(be))
    for i in range(0, len(be), 8):
        out[i:i + 8] = be[i:i + 8][::-1]
    return bytes(out)


def stats_le(le: bytes) -> dict:
    n = len(le) // 8
    vals = struct.unpack(f"<{n}d", le)
    finite = [v for v in vals if math.isfinite(v)]
    zeros = sum(1 for v in finite if v == 0.0)
    distinct = len(set(le[i:i + 8] for i in range(0, len(le), 8)))
    lead = 0
    while lead < n and vals[lead] == 0.0:
        lead += 1
    trail = 0
    while trail < n - lead and vals[n - 1 - trail] == 0.0:
        trail += 1
    return {
        "value_count": n,
        "finite_count": len(finite),
        "nonfinite_count": n - len(finite),
        "zero_count": zeros,
        "leading_zero_run": lead,
        "trailing_zero_run": trail,
        "negative_count": sum(1 for v in finite if v < 0.0),
        "distinct_bit_patterns": distinct,
        "min": min(finite) if finite else None,
        "max": max(finite) if finite else None,
    }


def degenerate_reason(st: dict) -> str | None:
    if st["finite_count"] == 0:
        return "no finite values"
    if st["zero_count"] == st["finite_count"]:
        return "all finite values are zero"
    if st["distinct_bit_patterns"] < 1000:
        return f"only {st['distinct_bit_patterns']} distinct values"
    if st["finite_count"] < 0.5 * st["value_count"]:
        return f"more than half non-finite ({st['nonfinite_count']})"
    return None


# ----------------------------------------------------------------------------- products list

def read_products(path: Path) -> list[dict]:
    with open(path, newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh, delimiter="\t"))
    if not rows:
        raise SystemExit(f"empty products list {path}")
    ids = [r["dp_id"] for r in rows]
    if len(set(ids)) != len(ids):
        raise SystemExit("duplicate dp_id in products list")
    return rows


def safe_name(dp_id: str) -> str:
    return dp_id.replace(":", "-")


def cmd_candidates(args) -> int:
    with open(args.obscore, newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    kept = []
    dropped = {}
    for r in rows:
        orig = r["obs_creator_did"].rsplit("?", 1)[-1]
        reason = None
        if not r["dp_id"].startswith("ADP."):
            reason = "not ADP"
        elif r["dp_id"] >= ADP_BEFORE:
            reason = "later esotk generation"
        elif not ORIG_RE.match(orig):
            reason = "ORIGFILE not ES_SOBF HR 1x1/2x1"
        elif not (17700 <= int(r["access_estsize"]) <= 17950):
            reason = "size not the 6-column 443262-pixel layout"
        elif r["proposal_id"].startswith(EXCLUDED_PROPOSAL_PREFIXES):
            reason = "quasar programme"
        elif not r["snr"] or float(r["snr"]) <= 0.0:
            reason = "snr <= 0"
        elif float(r["em_res_power"]) != 140000.0 or r["obs_release_date"] >= args.cutoff:
            reason = "mode or release date"
        if reason:
            dropped[reason] = dropped.get(reason, 0) + 1
            continue
        r["origfile"] = orig
        kept.append(r)
    # Greedy positional clustering (30 arcsec) in deterministic dp_id order: one target per cluster.
    kept.sort(key=lambda r: r["dp_id"])
    clusters: list[dict] = []
    for r in kept:
        ra, dec = float(r["s_ra"]), float(r["s_dec"])
        for c in clusters:
            dra = (ra - c["ra"] + 180.0) % 360.0 - 180.0
            sep = math.hypot(dra * math.cos(math.radians(dec)), dec - c["dec"]) * 3600.0
            if sep <= CLUSTER_ARCSEC:
                c["rows"].append(r)
                break
        else:
            clusters.append({"ra": ra, "dec": dec, "rows": [r]})
    with open(args.out, "w", encoding="utf-8") as fh:
        for ci, c in enumerate(clusters):
            for r in sorted(c["rows"], key=lambda r: (-float(r["snr"]), r["dp_id"])):
                name = " ".join(r["target_name"].replace("\t", " ").split())
                fh.write("\t".join([f"{ci:04d}", r["dp_id"], r["origfile"], name, r["proposal_id"], r["snr"],
                                    r["obs_release_date"], r["t_min"], r["s_ra"], r["s_dec"]]) + "\n")
    print(f"tap_rows={len(rows)} kept={len(kept)} clusters={len(clusters)} dropped={json.dumps(dropped, sort_keys=True)}",
          file=sys.stderr)
    return 0


def cmd_header(args) -> int:
    buf = Path(args.file).read_bytes()
    try:
        info = validate_prefix(buf)
    except ValueError as exc:
        print(f"BAD {exc}")
        return 0
    if "need" in info:
        print(f"MORE {info['need']}")
        return 0
    if args.expect_origfile and info["origfile"] != args.expect_origfile:
        print(f"BAD ORIGFILE {info['origfile']!r} != {args.expect_origfile!r}")
        return 0
    print(f"OK {info['data_start']} {info['file_bytes']} {info['procsoft']} {info['pipe_id']} {info['binning']}")
    return 0


def cmd_check_span(args) -> int:
    be = Path(args.file).read_bytes()
    if len(be) != SPAN_BYTES:
        print(f"span size {len(be)} != {SPAN_BYTES}", file=sys.stderr)
        return 1
    flux = to_le_struct(be[:COL_BYTES])
    st = stats_le(flux)
    reason = degenerate_reason(st)
    if reason:
        print(f"FLUX degenerate: {reason}", file=sys.stderr)
        return 1
    # ERR may legitimately be degenerate only if FLUX is; build/verify enforce per-series rules.
    print(json.dumps({"flux_min": st["min"], "flux_max": st["max"], "flux_zero": st["zero_count"],
                      "flux_nonfinite": st["nonfinite_count"]}))
    return 0


# ----------------------------------------------------------------------------- build / verify

def series_dir(data_root: Path, sid: str) -> Path:
    return data_root / "samples" / DATASET_ID / sid


def load_product(downloads: Path, row: dict) -> tuple[bytes, dict]:
    pdir = downloads / "products" / safe_name(row["dp_id"])
    meta = json.loads((pdir / "product.json").read_text())
    if meta["dp_id"] != row["dp_id"] or meta["origfile"] != row["origfile"]:
        raise SystemExit(f"product.json mismatch for {row['dp_id']}")
    hdr = (pdir / "header.fits").read_bytes()
    if hashlib.sha256(hdr).hexdigest() != row["header_sha256"]:
        raise SystemExit(f"header sha256 mismatch for {row['dp_id']}")
    info = validate_prefix(hdr)
    if "need" in info or info["data_start"] != int(row["data_start"]) or len(hdr) != info["data_start"]:
        raise SystemExit(f"header layout mismatch for {row['dp_id']}")
    span = (pdir / "flux_err.be").read_bytes()
    if len(span) != SPAN_BYTES or hashlib.sha256(span).hexdigest() != meta["span_sha256"]:
        raise SystemExit(f"span size/hash mismatch for {row['dp_id']}")
    return span, meta


def cmd_build(args) -> int:
    data_root = Path(args.data_root)
    downloads = Path(args.downloads)
    rows = read_products(Path(args.products))
    index_dir = data_root / "index" / DATASET_ID
    filt_dir = data_root / "filtered" / DATASET_ID
    index_dir.mkdir(parents=True, exist_ok=True)
    filt_dir.mkdir(parents=True, exist_ok=True)
    for sid, _, _ in SERIES:
        d = series_dir(data_root, sid)
        d.mkdir(parents=True, exist_ok=True)
        for old in d.glob("*.bin"):
            old.unlink()
    index_rows = []
    skipped = []
    totals = {sid: {"samples": 0, "bytes": 0, "zero": 0, "nonfinite": 0, "negative": 0, "lead": 0, "trail": 0}
              for sid, _, _ in SERIES}
    for row in sorted(rows, key=lambda r: r["dp_id"]):
        span, meta = load_product(downloads, row)
        for sid, col, field in SERIES:
            be = span[col * COL_BYTES:(col + 1) * COL_BYTES]
            le = to_le_struct(be)
            st = stats_le(le)
            reason = degenerate_reason(st)
            if reason:
                skipped.append({"dp_id": row["dp_id"], "series_id": sid, "reason": reason})
                print(f"skip {sid} {row['dp_id']}: {reason}")
                continue
            rel = Path("samples") / DATASET_ID / sid / f"{safe_name(row['dp_id'])}.bin"
            out = data_root / rel
            tmp = out.with_suffix(".bin.part")
            tmp.write_bytes(le)
            os.replace(tmp, out)
            t = totals[sid]
            t["samples"] += 1
            t["bytes"] += len(le)
            t["zero"] += st["zero_count"]
            t["nonfinite"] += st["nonfinite_count"]
            t["negative"] += st["negative_count"]
            t["lead"] += st["leading_zero_run"]
            t["trail"] += st["trailing_zero_run"]
            index_rows.append({
                "dataset_id": DATASET_ID,
                "series_id": sid,
                "sample_path": rel.as_posix(),
                "numeric_kind": "float",
                "bit_width": 64,
                "float_format": "ieee754",
                "endianness": "little",
                "element_size_bytes": 8,
                "sample_size_bytes": len(le),
                "value_count": st["value_count"],
                "source_field": f"SPECTRUM.{field}",
                "dp_id": row["dp_id"],
                "origfile": row["origfile"],
                "target_name": row["target_name"],
                "proposal_id": row["proposal_id"],
                "min": st["min"],
                "max": st["max"],
                "zero_count": st["zero_count"],
                "nonfinite_count": st["nonfinite_count"],
                "negative_count": st["negative_count"],
                "leading_zero_run": st["leading_zero_run"],
                "trailing_zero_run": st["trailing_zero_run"],
                "sha256": hashlib.sha256(le).hexdigest(),
            })
    with open(index_dir / "samples.jsonl", "w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    stats = {"products": len(rows), "series": totals, "skipped": skipped}
    (filt_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n")
    for sid, t in totals.items():
        vals = t["samples"] * NPIX
        print(f"series {sid}: samples={t['samples']} bytes={t['bytes']} zero_frac={t['zero'] / max(vals, 1):.5f} "
              f"edge_zero_frac={(t['lead'] + t['trail']) / max(vals, 1):.5f} nonfinite={t['nonfinite']} "
              f"negative_frac={t['negative'] / max(vals, 1):.5f}")
    if not index_rows:
        raise SystemExit("no samples produced")
    return 0


def parse_manifest_series(path: Path) -> dict:
    """Minimal TOML reader for the [[series]] id/sample_count/total_size_bytes fields."""
    out = {}
    cur = None
    for line in path.read_text(encoding="utf-8").splitlines():
        s = line.strip()
        if s == "[[series]]":
            cur = {}
            continue
        if s.startswith("["):
            cur = None
            continue
        if cur is None or "=" not in s:
            continue
        k, v = (x.strip() for x in s.split("=", 1))
        if k == "id":
            cur["id"] = v.strip('"')
            out[cur["id"]] = cur
        elif k in ("sample_count", "total_size_bytes"):
            cur[k] = int(v)
    return out


def cmd_verify(args) -> int:
    data_root = Path(args.data_root)
    downloads = Path(args.downloads)
    rows = read_products(Path(args.products))
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    index = {}
    with open(index_path, encoding="utf-8") as fh:
        for line in fh:
            r = json.loads(line)
            key = (r["series_id"], r["dp_id"])
            if key in index:
                raise SystemExit(f"duplicate index row {key}")
            index[key] = r
    errors = []
    expected_keys = set()
    counts = {sid: [0, 0] for sid, _, _ in SERIES}
    for row in rows:
        pdir = downloads / "products" / safe_name(row["dp_id"])
        hdr = (pdir / "header.fits").read_bytes()
        if hashlib.sha256(hdr).hexdigest() != row["header_sha256"]:
            errors.append(f"{row['dp_id']}: header sha256")
            continue
        info = validate_prefix(hdr)
        if "need" in info or info["data_start"] != int(row["data_start"]):
            errors.append(f"{row['dp_id']}: header layout")
            continue
        span = (pdir / "flux_err.be").read_bytes()
        if len(span) != SPAN_BYTES:
            errors.append(f"{row['dp_id']}: span size")
            continue
        for sid, col, field in SERIES:
            be = span[col * COL_BYTES:(col + 1) * COL_BYTES]
            le = to_le_array(be)
            # independent stats: array-based
            arr = array.array("d")
            arr.frombytes(le)
            if sys.byteorder != "little":
                arr.byteswap()
            finite = [v for v in arr if v == v and v not in (float("inf"), float("-inf"))]
            nz = sum(1 for v in finite if v != 0.0)
            distinct = len({le[i:i + 8] for i in range(0, len(le), 8)})
            degenerate = (not finite) or nz == 0 or distinct < 1000 or len(finite) < 0.5 * len(arr)
            key = (sid, row["dp_id"])
            if degenerate:
                if key in index:
                    errors.append(f"{key}: degenerate sample present in index")
                continue
            expected_keys.add(key)
            r = index.get(key)
            if r is None:
                errors.append(f"{key}: missing from index")
                continue
            path = data_root / r["sample_path"]
            got = path.read_bytes()
            if got != le:
                errors.append(f"{key}: sample bytes differ from independent decode")
                continue
            if r["sample_size_bytes"] != len(got) or r["value_count"] != NPIX or r["element_size_bytes"] != 8:
                errors.append(f"{key}: size fields")
            if r["numeric_kind"] != "float" or r["bit_width"] != 64 or r["endianness"] != "little" \
                    or r.get("float_format") != "ieee754" or r["dataset_id"] != DATASET_ID:
                errors.append(f"{key}: type fields")
            if r["sha256"] != hashlib.sha256(got).hexdigest():
                errors.append(f"{key}: sha256")
            if r["min"] != min(finite) or r["max"] != max(finite):
                errors.append(f"{key}: min/max {r['min']}/{r['max']} vs {min(finite)}/{max(finite)}")
            if r["zero_count"] != len(finite) - nz or r["nonfinite_count"] != len(arr) - len(finite):
                errors.append(f"{key}: zero/nonfinite counts")
            counts[sid][0] += 1
            counts[sid][1] += len(got)
    extra = set(index) - expected_keys
    if extra:
        errors.append(f"{len(extra)} unexpected index rows, e.g. {sorted(extra)[:3]}")
    on_disk = set()
    for sid, _, _ in SERIES:
        for p in series_dir(data_root, sid).glob("*"):
            on_disk.add(p.relative_to(data_root).as_posix())
    listed = {index[k]["sample_path"] for k in index}
    if on_disk != listed:
        errors.append(f"sample files on disk differ from index: {len(on_disk ^ listed)} paths")
    if args.manifest:
        man = parse_manifest_series(Path(args.manifest))
        for sid, (n, b) in counts.items():
            m = man.get(sid)
            if m is None:
                errors.append(f"manifest lacks series {sid}")
            elif m.get("sample_count") != n or m.get("total_size_bytes") != b:
                errors.append(f"manifest {sid}: sample_count/total_size_bytes {m.get('sample_count')}/{m.get('total_size_bytes')} "
                              f"!= realized {n}/{b}")
    for sid, (n, b) in counts.items():
        print(f"series {sid}: samples={n} bytes={b}")
        if n and n * NPIX < 10000:
            errors.append(f"{sid}: below value floor")
    if errors:
        for e in errors[:50]:
            print("ERROR", e)
        raise SystemExit(f"verify failed with {len(errors)} errors")
    print("verify ok")
    return 0


# ----------------------------------------------------------------------------- selftest

def _card(key: str, value: str) -> bytes:
    if key.startswith("HIERARCH"):
        s = f"{key} = {value}"
    else:
        s = f"{key:<8}= {value:>20}" if not value.startswith("'") else f"{key:<8}= {value}"
    return s.ljust(80).encode("ascii")


def _q(s: str) -> str:
    return "'" + s.ljust(8) + "'"


def synthetic_file(npix_values: list[list[float]] | None = None, procsoft=EXPECTED_PROCSOFT, extra_cards=0) -> tuple[bytes, list[bytes]]:
    prim = [
        _card("SIMPLE", "T"), _card("BITPIX", "8"), _card("NAXIS", "0"), _card("EXTEND", "T"),
        _card("INSTRUME", _q("ESPRESSO")), _card("PRODCATG", _q("SCIENCE.SPECTRUM")),
        _card("PROCSOFT", _q(procsoft)), _card("FLUXCAL", _q("ABSOLUTE")), _card("SPEC_RES", "140000."),
        _card("ORIGFILE", _q("ES_SOBF_2174806_2018-09-03T09:11:43.369_HR_2x1_U3.fits")),
        _card("WAVELMIN", "377.200274400483"), _card("SPEC_BIN", "0.000910401878263656"),
        _card("HIERARCH ESO INS MODE", _q("SINGLEHR")), _card("HIERARCH ESO PRO REC1 PIPE ID", _q(EXPECTED_PIPE)),
        _card("HIERARCH ESO DET BINX", "2"), _card("HIERARCH ESO DET BINY", "1"),
    ]
    prim += [_card("COMMENT", "") for _ in range(extra_cards)]
    prim.append(b"END".ljust(80))
    p = b"".join(prim)
    p += b" " * (-len(p) % BLOCK)
    ext = [
        _card("XTENSION", _q("BINTABLE")), _card("BITPIX", "8"), _card("NAXIS", "2"),
        _card("NAXIS1", str(ROW_BYTES)), _card("NAXIS2", "1"), _card("PCOUNT", "0"), _card("GCOUNT", "1"),
        _card("TFIELDS", "6"), _card("EXTNAME", _q("SPECTRUM")), _card("NELEM", str(NPIX)),
    ]
    for i, (name, form) in enumerate([("WAVE", "D"), ("FLUX", "D"), ("ERR", "D"), ("SNR", "D"), ("QUAL", "J"), ("CONTRIB", "J")], 1):
        ext.append(_card(f"TTYPE{i}", _q(name)))
        ext.append(_card(f"TFORM{i}", _q(f"{NPIX}{form}")))
        if name in ("FLUX", "ERR"):
            ext.append(_card(f"TUNIT{i}", _q(UNIT)))
    ext.append(b"END".ljust(80))
    e = b"".join(ext)
    e += b" " * (-len(e) % BLOCK)
    import random
    rnd = random.Random(7)
    cols = []
    for c in range(4):
        vals = [0.0] * 50 + [rnd.uniform(-1e-15, 5e-13) * (1 + c) for _ in range(NPIX - 100)] + [0.0] * 50
        if c == 1:
            vals[1000] = float("nan")
        cols.append(struct.pack(f">{NPIX}d", *vals))
    cols.append(struct.pack(f">{NPIX}i", *([0] * NPIX)))
    cols.append(struct.pack(f">{NPIX}i", *([1] * NPIX)))
    data = b"".join(cols)
    assert len(data) == ROW_BYTES
    data += b"\0" * (-len(data) % BLOCK)
    return p + e + data, cols


def cmd_selftest(args) -> int:
    blob, cols = synthetic_file()
    info = validate_prefix(blob[:200000])
    assert "need" not in info, info
    ds = info["data_start"]
    assert ds == 2 * BLOCK, ds
    assert info["file_bytes"] == len(blob), (info["file_bytes"], len(blob))
    assert info["binning"] == "2x1"
    assert validate_prefix(blob[:BLOCK + 80]).get("need"), "short prefix must ask for more"
    # longer primary header moves the data start; offsets must follow the END card
    blob2, _ = synthetic_file(extra_cards=40)
    info2 = validate_prefix(blob2[:200000])
    assert info2["data_start"] == 3 * BLOCK, info2
    span = blob[ds + SPAN_OFFSET: ds + SPAN_OFFSET + SPAN_BYTES]
    assert span[:COL_BYTES] == cols[1] and span[COL_BYTES:] == cols[2]
    le1 = to_le_struct(span[:COL_BYTES])
    le2 = to_le_array(span[:COL_BYTES])
    assert le1 == le2, "decoders disagree"
    assert struct.unpack("<d", le1[8 * 60:8 * 61])[0] == struct.unpack(">d", cols[1][8 * 60:8 * 61])[0]
    st = stats_le(le1)
    assert st["nonfinite_count"] == 1 and st["leading_zero_run"] == 50 and st["trailing_zero_run"] == 50, st
    assert degenerate_reason(st) is None
    assert degenerate_reason(stats_le(b"\0" * COL_BYTES)) is not None
    bad, _ = synthetic_file(procsoft="esotk/0.9.6")
    try:
        validate_prefix(bad[:200000])
        raise AssertionError("wrong PROCSOFT accepted")
    except ValueError:
        pass
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "span.be"
        p.write_bytes(span)
        assert cmd_check_span(argparse.Namespace(file=str(p))) == 0
    print("selftest ok")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    p = sub.add_parser("candidates")
    p.add_argument("obscore")
    p.add_argument("out")
    p.add_argument("--cutoff", default="2026-11-30T00:00:00Z")
    p = sub.add_parser("header")
    p.add_argument("file")
    p.add_argument("--expect-origfile", default="")
    p = sub.add_parser("check-span")
    p.add_argument("file")
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--data-root", required=True)
        p.add_argument("--downloads", required=True)
        p.add_argument("--products", required=True)
        if name == "verify":
            p.add_argument("--manifest", default="")
    args = ap.parse_args(argv)
    return {
        "selftest": cmd_selftest, "candidates": cmd_candidates, "header": cmd_header,
        "check-span": cmd_check_span, "build": cmd_build, "verify": cmd_verify,
    }[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
