#!/usr/bin/env python3
"""PROBA2/LYRA Level-2 standard daily FITS: download planning, semantic
checks, and build of the CHANNEL2 (Herzberg) and CHANNEL4 (Zirconium)
irradiance columns as raw little-endian float64 samples.

Pure standard library.  Subcommands:
  plan             promote complete .part files, list pending downloads
  check-downloads  fully validate every downloaded file, record SHA-256
  build            decode, apply the sample policy, write samples + index
"""
import argparse
import collections
import hashlib
import json
import math
import os
import struct
import sys
from array import array

DATASET_ID = "proba2_lyra_lev2_herzberg_zirconium_irradiance_f64"
BASE_URL = "https://proba2.sidc.be/lyra/data/bsd"
BLOCK = 2880
ROW_BYTES = 45
ALGOR_V = "EDG=2.1  BSDG=1.0"
MAX_ROWS = 1728000  # 86400 s / 0.05 s
MIN_ROWS = 1500000

# (TTYPE, TFORM, TUNIT, byte offset)
EXPECTED_COLUMNS = [
    ("TIME", "1D", "s", 0),
    ("CHANNEL1", "1D", "W/m**2", 8),
    ("CHANNEL2", "1D", "W/m**2", 16),
    ("CHANNEL3", "1D", "W/m**2", 24),
    ("CHANNEL4", "1D", "W/m**2", 32),
    ("WARNING", "5A", "", 40),
]

SERIES = [
    ("lyra_ch2_herzberg_irradiance_f64", "CHANNEL2"),
    ("lyra_ch4_zirconium_irradiance_f64", "CHANNEL4"),
]

# Sample policy (shared with verify_lyra.py, which re-implements it).
MAX_NONFINITE_FRACTION = 0.20
MIN_DISTINCT_FINITE = 1000
MAX_MODE_FRACTION = 0.80


def log(msg):
    print(msg, flush=True)


def read_inventory(path):
    rows = []
    with open(path, encoding="utf-8") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            line = line.rstrip("\n")
            if not line:
                continue
            rec = dict(zip(header, line.split("\t")))
            rec["size_bytes"] = int(rec["size_bytes"])
            rec["naxis2"] = int(rec["naxis2"])
            rows.append(rec)
    if not rows:
        raise SystemExit("empty inventory")
    return rows


def file_url(rec):
    y, m, d = rec["date"].split("-")
    return f"{BASE_URL}/{y}/{m}/{d}/{rec['filename']}"


# ---------------------------------------------------------------- FITS

def card_value(card):
    body = card[10:]
    s = body.strip()
    if s.startswith("'"):
        out = []
        i = 1
        while i < len(s):
            ch = s[i]
            if ch == "'":
                if i + 1 < len(s) and s[i + 1] == "'":
                    out.append("'")
                    i += 2
                    continue
                break
            out.append(ch)
            i += 1
        return "".join(out).rstrip()
    return s.split("/", 1)[0].strip()


def parse_header(data, offset):
    """Parse one FITS header starting at offset; return (cards, data_start).

    The header end is located by scanning 80-byte cards for END inside
    2880-byte blocks; the data start is the next block boundary."""
    if offset % BLOCK:
        raise ValueError("header offset not block aligned")
    cards = collections.OrderedDict()
    history = []
    pos = offset
    while True:
        if pos + 80 > len(data):
            raise ValueError("FITS header has no END card")
        raw = data[pos:pos + 80]
        try:
            card = raw.decode("ascii")
        except UnicodeDecodeError:
            raise ValueError("non-ASCII FITS header card")
        pos += 80
        key = card[:8].rstrip()
        if key == "END":
            if card[8:].strip():
                raise ValueError("malformed END card")
            break
        if key in ("HISTORY", "COMMENT"):
            history.append(card.rstrip())
            continue
        if card[8:10] == "= ":
            if key in cards:
                raise ValueError(f"duplicate keyword {key}")
            cards[key] = card_value(card)
    end = ((pos + BLOCK - 1) // BLOCK) * BLOCK
    if data[pos:end].strip(b" "):
        raise ValueError("non-blank header padding")
    return cards, history, end


def parse_lyra(data, rec):
    """Validate a LYRA lev2_std file; return a dict of layout facts."""
    p, p_hist, d0 = parse_header(data, 0)
    want_p = {
        "SIMPLE": "T", "BITPIX": "8", "NAXIS": "0", "EXTEND": "T",
        "TELESCOP": "PROBA2", "INSTRUME": "LYRA", "OBS_MODE": "standard",
        "LEVEL": "2", "ALGOR_V": ALGOR_V, "FILENAME": rec["filename"],
    }
    for k, v in want_p.items():
        if p.get(k) != v:
            raise ValueError(f"primary header {k}={p.get(k)!r}, expected {v!r}")
    if not p.get("DATE-OBS", "").startswith(rec["date"]):
        raise ValueError(f"DATE-OBS {p.get('DATE-OBS')!r} not on {rec['date']}")
    b, b_hist, t0 = parse_header(data, d0)
    want_b = {
        "XTENSION": "BINTABLE", "BITPIX": "8", "NAXIS": "2", "NAXIS1": str(ROW_BYTES),
        "PCOUNT": "0", "GCOUNT": "1", "TFIELDS": "6", "EXTNAME": "IRRAD LEVEL 2",
    }
    for k, v in want_b.items():
        if b.get(k) != v:
            raise ValueError(f"BINTABLE header {k}={b.get(k)!r}, expected {v!r}")
    offset = 0
    for i, (ttype, tform, tunit, off) in enumerate(EXPECTED_COLUMNS, start=1):
        got = (b.get(f"TTYPE{i}"), b.get(f"TFORM{i}"), b.get(f"TUNIT{i}", ""))
        if got != (ttype, tform, tunit):
            raise ValueError(f"column {i} is {got!r}, expected {(ttype, tform, tunit)!r}")
        if offset != off:
            raise ValueError(f"column {i} offset {offset}, expected {off}")
        width = {"1D": 8, "5A": 5}[tform]
        offset += width
    if offset != ROW_BYTES:
        raise ValueError("TFORM widths do not sum to NAXIS1")
    if f"TTYPE7" in b or f"TFORM7" in b:
        raise ValueError("unexpected extra column")
    for k in b:
        if k.startswith("TSCAL") or k.startswith("TZERO"):
            raise ValueError(f"unexpected scaling keyword {k}")
    n = int(b["NAXIS2"])
    if n != rec["naxis2"]:
        raise ValueError(f"NAXIS2 {n} != pinned {rec['naxis2']}")
    if not (MIN_ROWS <= n <= MAX_ROWS):
        raise ValueError(f"NAXIS2 {n} outside 50 ms era bounds")
    t_end = t0 + n * ROW_BYTES
    padded = ((t_end + BLOCK - 1) // BLOCK) * BLOCK
    if len(data) != padded:
        raise ValueError(f"file length {len(data)} != padded table end {padded} (extra HDUs?)")
    if data[t_end:padded].strip(b"\0"):
        raise ValueError("non-zero table padding")
    return {
        "rows": n, "table_start": t0, "algor_v": p["ALGOR_V"],
        "fits_date": p.get("DATE", ""), "date_obs": p.get("DATE-OBS", ""),
        "date_end": p.get("DATE-END", ""), "history": p_hist + b_hist,
    }


def extract_column_le(data, t0, n, col_off):
    """Gather an 8-byte big-endian column and byte-reverse it to little-endian
    using strided slices (byte j of the LE word = byte 7-j of the BE word)."""
    out = bytearray(8 * n)
    end = t0 + n * ROW_BYTES
    for j in range(8):
        out[j::8] = data[t0 + col_off + 7 - j:end:ROW_BYTES]
    return bytes(out)


def check_time(data, info):
    """TIME (seconds of day) must be finite, inside the day, and on the 50 ms
    lattice: >= 90% of consecutive steps equal 50 ms within 1 ms."""
    t = array("d", extract_column_le(data, info["table_start"], info["rows"], 0))
    if sys.byteorder != "little":
        t.byteswap()
    bad = 0
    good_steps = 0
    nonincreasing = 0
    prev = None
    for x in t:
        if not math.isfinite(x) or x < -1.0 or x > 86401.0:
            bad += 1
        if prev is not None:
            dt = x - prev
            if abs(dt - 0.05) <= 0.001:
                good_steps += 1
            if dt <= 0:
                nonincreasing += 1
        prev = x
    steps = len(t) - 1
    frac = good_steps / steps if steps else 0.0
    if bad:
        raise ValueError(f"{bad} TIME values non-finite or outside the day")
    if frac < 0.90:
        raise ValueError(f"only {frac:.4f} of TIME steps are 50 ms")
    return {"time_first_s": t[0], "time_last_s": t[-1],
            "time_50ms_step_fraction": round(frac, 6),
            "time_nonincreasing_steps": nonincreasing}


def warning_counts(data, info):
    c = collections.Counter()
    t0, n = info["table_start"], info["rows"]
    for i in range(n):
        o = t0 + i * ROW_BYTES + 40
        c[data[o:o + 5]] += 1
    return {k.decode("ascii", "replace"): v for k, v in c.most_common(10)}


def column_stats(le_bytes):
    a = array("d", le_bytes)
    if sys.byteorder != "little":
        a.byteswap()
    n = len(a)
    nan = inf = 0
    finite = []
    for x in a:
        if x != x:
            nan += 1
        elif x in (math.inf, -math.inf):
            inf += 1
        else:
            finite.append(x)
    # mode over the stored 64-bit patterns (NaN payloads counted as patterns)
    words = array("Q", le_bytes)
    if sys.byteorder != "little":
        words.byteswap()
    mode_word, mode_count = collections.Counter(words).most_common(1)[0]
    return {
        "value_count": n,
        "nan_count": nan,
        "inf_count": inf,
        "nonfinite_count": nan + inf,
        "nonfinite_fraction": (nan + inf) / n if n else 1.0,
        "distinct_finite": len(set(finite)),
        "mode_fraction": mode_count / n if n else 1.0,
        "min": min(finite) if finite else None,
        "max": max(finite) if finite else None,
    }


def policy_reason(st):
    if st["value_count"] < 1000:
        return "fewer than 1000 rows"
    if st["nonfinite_fraction"] > MAX_NONFINITE_FRACTION:
        return f"non-finite fraction {st['nonfinite_fraction']:.4f} > {MAX_NONFINITE_FRACTION}"
    if st["distinct_finite"] < MIN_DISTINCT_FINITE:
        return f"only {st['distinct_finite']} distinct finite values"
    if st["mode_fraction"] >= MAX_MODE_FRACTION:
        return f"one value holds {st['mode_fraction']:.4f} of rows"
    return None


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 22), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------- commands

def cmd_plan(args):
    inv = read_inventory(args.inventory)
    ddir = os.path.join(args.downloads, "daily")
    os.makedirs(ddir, exist_ok=True)
    declared = {r["filename"] for r in inv}
    for name in sorted(os.listdir(ddir)):
        base = name[:-5] if name.endswith(".part") else name
        if base not in declared:
            log(f"removing undeclared file {name}")
            os.remove(os.path.join(ddir, name))
    pending = []
    for r in inv:
        final = os.path.join(ddir, r["filename"])
        part = final + ".part"
        if os.path.exists(final):
            if os.path.getsize(final) == r["size_bytes"]:
                continue
            log(f"size mismatch on {r['filename']}; refetching")
            os.remove(final)
        if os.path.exists(part):
            sz = os.path.getsize(part)
            if sz == r["size_bytes"]:
                if r.get("sha256", "-") not in ("", "-") and sha256_file(part) != r["sha256"]:
                    log(f"sha256 mismatch on {r['filename']}; discarding")
                    os.remove(part)
                else:
                    os.replace(part, final)
                    log(f"complete {r['filename']} ({sz} bytes)")
                    continue
            elif sz > r["size_bytes"]:
                log(f"oversize partial {r['filename']} ({sz}); discarding")
                os.remove(part)
        pending.append((file_url(r), part))
    with open(args.pending, "w", encoding="utf-8") as fh:
        for url, part in pending:
            fh.write(f"{url}\t{part}\n")
    log(f"plan: {len(inv) - len(pending)} complete, {len(pending)} pending")


def cmd_check_downloads(args):
    inv = read_inventory(args.inventory)
    ddir = os.path.join(args.downloads, "daily")
    out = []
    for r in inv:
        path = os.path.join(ddir, r["filename"])
        with open(path, "rb") as fh:
            data = fh.read()
        if len(data) != r["size_bytes"]:
            raise SystemExit(f"{r['filename']}: size {len(data)} != {r['size_bytes']}")
        digest = hashlib.sha256(data).hexdigest()
        if r.get("sha256", "-") not in ("", "-") and digest != r["sha256"]:
            raise SystemExit(f"{r['filename']}: sha256 mismatch")
        try:
            info = parse_lyra(data, r)
            tinfo = check_time(data, info)
        except ValueError as exc:
            raise SystemExit(f"{r['filename']}: invalid LYRA lev2 file: {exc}")
        for _, field in SERIES:
            off = dict((c[0], c[3]) for c in EXPECTED_COLUMNS)[field]
            st = column_stats(extract_column_le(data, info["table_start"], info["rows"], off))
            if st["nonfinite_count"] == st["value_count"]:
                raise SystemExit(f"{r['filename']}: {field} entirely non-finite")
        log(f"ok {r['filename']} rows={info['rows']} 50ms_steps={tinfo['time_50ms_step_fraction']}")
        out.append((r["filename"], digest))
    with open(os.path.join(args.downloads, "observed_sha256.tsv"), "w", encoding="utf-8") as fh:
        fh.write("filename\tsha256\n")
        for fn, d in out:
            fh.write(f"{fn}\t{d}\n")
    log(f"check-downloads: {len(out)} files valid")


def cmd_build(args):
    inv = read_inventory(args.inventory)
    root = args.data_root
    ddir = os.path.join(root, "downloads", DATASET_ID, "daily")
    sdir = os.path.join(root, "samples", DATASET_ID)
    idir = os.path.join(root, "index", DATASET_ID)
    fdir = os.path.join(root, "filtered", DATASET_ID)
    for sid, _ in SERIES:
        os.makedirs(os.path.join(sdir, sid), exist_ok=True)
        for name in os.listdir(os.path.join(sdir, sid)):
            os.remove(os.path.join(sdir, sid, name))
    os.makedirs(idir, exist_ok=True)
    os.makedirs(fdir, exist_ok=True)
    offsets = dict((c[0], c[3]) for c in EXPECTED_COLUMNS)
    index_rows = []
    dropped = []
    totals = {sid: {"samples": 0, "bytes": 0, "values": 0, "nonfinite": 0} for sid, _ in SERIES}
    for r in inv:
        path = os.path.join(ddir, r["filename"])
        with open(path, "rb") as fh:
            data = fh.read()
        if len(data) != r["size_bytes"]:
            raise SystemExit(f"{r['filename']}: size mismatch")
        source_sha = hashlib.sha256(data).hexdigest()
        if r.get("sha256", "-") not in ("", "-") and source_sha != r["sha256"]:
            raise SystemExit(f"{r['filename']}: sha256 mismatch")
        info = parse_lyra(data, r)
        tinfo = check_time(data, info)
        warn = warning_counts(data, info)
        ymd = r["date"].replace("-", "")
        for sid, field in SERIES:
            le = extract_column_le(data, info["table_start"], info["rows"], offsets[field])
            st = column_stats(le)
            reason = policy_reason(st)
            if reason:
                dropped.append({"date": r["date"], "series_id": sid, "reason": reason})
                log(f"drop {r['date']} {sid}: {reason}")
                continue
            rel = f"samples/{DATASET_ID}/{sid}/{ymd}.f64"
            with open(os.path.join(root, rel), "wb") as fh:
                fh.write(le)
            row = {
                "dataset_id": DATASET_ID,
                "series_id": sid,
                "sample_path": rel,
                "numeric_kind": "float",
                "bit_width": 64,
                "float_format": "ieee754",
                "endianness": "little",
                "element_size_bytes": 8,
                "sample_size_bytes": len(le),
                "value_count": st["value_count"],
                "date": r["date"],
                "source_file": r["filename"],
                "source_url": file_url(r),
                "source_sha256": source_sha,
                "source_field": field,
                "algor_v": info["algor_v"],
                "fits_date": info["fits_date"],
                "date_obs": info["date_obs"],
                "date_end": info["date_end"],
                "history_cards": info["history"],
                "naxis2": info["rows"],
                "nan_count": st["nan_count"],
                "inf_count": st["inf_count"],
                "nonfinite_count": st["nonfinite_count"],
                "distinct_finite": st["distinct_finite"],
                "mode_fraction": round(st["mode_fraction"], 8),
                "min": st["min"],
                "max": st["max"],
                "sha256": hashlib.sha256(le).hexdigest(),
                "warning_code_counts": warn,
            }
            row.update(tinfo)
            index_rows.append(row)
            t = totals[sid]
            t["samples"] += 1
            t["bytes"] += len(le)
            t["values"] += st["value_count"]
            t["nonfinite"] += st["nonfinite_count"]
        log(f"built {r['date']} rows={info['rows']}")
    with open(os.path.join(idir, "samples.jsonl"), "w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    stats = {"dataset_id": DATASET_ID, "inventory_days": len(inv), "dropped": dropped, "totals": totals}
    with open(os.path.join(fdir, "ingest_stats.json"), "w", encoding="utf-8") as fh:
        json.dump(stats, fh, indent=2, sort_keys=True)
    for sid, t in totals.items():
        log(f"series {sid}: samples={t['samples']} bytes={t['bytes']} values={t['values']} nonfinite={t['nonfinite']}")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan")
    p.add_argument("--inventory", required=True)
    p.add_argument("--downloads", required=True)
    p.add_argument("--pending", required=True)
    p = sub.add_parser("check-downloads")
    p.add_argument("--inventory", required=True)
    p.add_argument("--downloads", required=True)
    p = sub.add_parser("build")
    p.add_argument("--inventory", required=True)
    p.add_argument("--data-root", required=True)
    args = ap.parse_args()
    {"plan": cmd_plan, "check-downloads": cmd_check_downloads, "build": cmd_build}[args.cmd](args)


if __name__ == "__main__":
    main()
