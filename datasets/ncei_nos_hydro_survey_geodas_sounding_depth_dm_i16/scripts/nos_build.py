#!/usr/bin/env python3
"""Build int16 decimetre sounding-depth samples, one per NOS hydrographic survey.

Input : downloads/<id>/download_manifest.tsv (written by download.sh) and the
        GEODAS files downloads/<id>/xyz/<H>.xyz.gz listed there as 'ok'.
Output: samples/<id>/<series>/<H>.bin (little-endian int16, file order),
        index/<id>/samples.jsonl, filtered/<id>/survey_status.jsonl.

Per survey (whole-survey decisions; values are never clipped or imputed):
  * header must be exactly 'survey_id,lat,long,depth,quality_code,active';
    every row must have 6 fields, survey_id == H number, depth matching
    -?D+.D (exactly one decimal), active in {0,1}, quality_code an integer,
    else the survey is excluded (malformed / not_one_decimal);
  * keep rows with active == '1' (quality_code is NOT filtered, only counted);
  * depth_dm = sign * (int(integer part) * 10 + decimal digit) (exact, no
    float); any value outside int16 excludes the survey (int16_range);
  * screens: >= 1000 kept soundings (too_few); >= 0.75 of values on the
    imperial foot lattice {round(k * 3.048)} (off_lattice); >= 10 distinct
    values (low_distinct); no single value > 50% of the survey (stale_fill);
    payload not identical to an earlier survey (duplicate).
"""
import argparse
import hashlib
import json
import os
import re
import sys
import zlib
from array import array
import gzip

DATASET_ID = "ncei_nos_hydro_survey_geodas_sounding_depth_dm_i16"
SERIES_ID = "sounding_depth_dm_i16"
HEADER = "survey_id,lat,long,depth,quality_code,active"
DEPTH_RE = re.compile(r"^(-?)(\d+)\.(\d)$")
INT_RE = re.compile(r"^\d+$")
MIN_VALUES = 1000
MIN_LATTICE = 0.75
MIN_DISTINCT = 10
MAX_MODE_SHARE = 0.50


def foot_lattice_dm(v):
    """True when decimetre value v equals round(k * 3.048) for an integer k.

    k * 3.048 = 3048k / 1000 is never a .5 tie (48k = 500 mod 1000 has no
    integer solution), so integer rounding is unambiguous.
    """
    k0 = (v * 1000) // 3048
    for k in (k0 - 1, k0, k0 + 1, k0 + 2):
        n = 3048 * k
        r = (n + 500) // 1000  # floor((n + 500) / 1000) == round-half-up
        if r == v:
            return True
    return False


def decode_survey(path, sid):
    with gzip.open(path, "rb") as f:
        raw = f.read()
    text = raw.decode("ascii")
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    if not lines or lines[0].rstrip("\r") != HEADER:
        raise ValueError("malformed", "bad header %r" % (lines[0][:80] if lines else ""))
    vals = []
    n_rows = n_inactive = 0
    qc = {}
    for ln, line in enumerate(lines[1:], start=2):
        parts = line.rstrip("\r").split(",")
        if len(parts) != 6:
            raise ValueError("malformed", "line %d has %d fields" % (ln, len(parts)))
        s, lat, lon, depth, q, act = parts
        if s != sid:
            raise ValueError("malformed", "line %d survey_id %r" % (ln, s))
        try:
            float(lat), float(lon)
        except ValueError:
            raise ValueError("malformed", "line %d lat/long %r %r" % (ln, lat, lon))
        if not INT_RE.match(q) or act not in ("0", "1"):
            raise ValueError("malformed", "line %d quality/active %r %r" % (ln, q, act))
        m = DEPTH_RE.match(depth)
        if not m:
            raise ValueError("not_one_decimal", "line %d depth %r" % (ln, depth))
        n_rows += 1
        if act != "1":
            n_inactive += 1
            continue
        qc[q] = qc.get(q, 0) + 1
        v = int(m.group(2)) * 10 + int(m.group(3))
        if m.group(1):
            v = -v
        if not -32768 <= v <= 32767:
            raise ValueError("int16_range", "line %d depth %r" % (ln, depth))
        vals.append(v)
    info = {"rows_total": n_rows, "rows_inactive": n_inactive,
            "quality_code_counts": dict(sorted(qc.items()))}
    return vals, info


def screen(vals):
    st = {"n_values": len(vals)}
    if len(vals) < MIN_VALUES:
        return "too_few", "%d < %d active soundings" % (len(vals), MIN_VALUES), st
    counts = {}
    for v in vals:
        counts[v] = counts.get(v, 0) + 1
    on = sum(c for v, c in counts.items() if foot_lattice_dm(v))
    mode_v, mode_c = max(counts.items(), key=lambda kv: (kv[1], -kv[0]))
    st.update({"distinct": len(counts), "foot_lattice_frac": round(on / len(vals), 6),
               "min": min(vals), "max": max(vals), "mode_value": mode_v,
               "mode_share": round(mode_c / len(vals), 6)})
    if on / len(vals) < MIN_LATTICE:
        return "off_lattice", "foot-lattice fraction %.3f < %.2f" % (on / len(vals), MIN_LATTICE), st
    if len(counts) < MIN_DISTINCT:
        return "low_distinct", "%d distinct values" % len(counts), st
    if mode_c / len(vals) > MAX_MODE_SHARE:
        return "stale_fill", "value %d fills %.3f" % (mode_v, mode_c / len(vals)), st
    return None, None, st


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_tsv(path):
    with open(path) as f:
        hdr = f.readline().rstrip("\n").split("\t")
        return [dict(zip(hdr, l.rstrip("\n").split("\t"))) for l in f if l.strip()]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--sources", required=True)
    a = ap.parse_args()
    root = a.data_root
    dl = os.path.join(root, "downloads", DATASET_ID)
    out_dir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    idx_dir = os.path.join(root, "index", DATASET_ID)
    filt_dir = os.path.join(root, "filtered", DATASET_ID)
    for d in (out_dir, idx_dir, filt_dir):
        os.makedirs(d, exist_ok=True)
    for f in os.listdir(out_dir):
        if f.endswith(".bin"):
            os.remove(os.path.join(out_dir, f))

    sources = read_tsv(a.sources)
    src_by_id = {s["survey_id"]: s for s in sources}
    ledger_path = os.path.join(dl, "download_manifest.tsv")
    if not os.path.isfile(ledger_path):
        sys.exit("missing %s (run download.sh)" % ledger_path)
    ledger = read_tsv(ledger_path)
    if [r["survey_id"] for r in ledger] != [s["survey_id"] for s in sources]:
        sys.exit("download_manifest.tsv does not list exactly the sources.tsv surveys in order")

    status, index_rows, seen, reasons = [], [], {}, {}
    for r in ledger:
        sid = r["survey_id"]
        s = src_by_id[sid]
        rec = {"survey_id": sid, "range": s["range"], "survey_year": s["survey_year"],
               "source_url": s["url"], "download_status": r["status"]}
        reason = detail = None
        vals = None
        if r["status"] != "ok":
            reason, detail = "not_downloaded", r["status"]
        else:
            path = os.path.join(dl, "xyz", sid + ".xyz.gz")
            if not os.path.isfile(path) or sha256_file(path) != r["sha256"]:
                sys.exit("local file missing or sha256 differs from ledger: %s" % path)
            try:
                vals, info = decode_survey(path, sid)
                rec.update(info)
                reason, detail, st = screen(vals)
                rec.update(st)
            except (ValueError, UnicodeDecodeError, OSError, EOFError, zlib.error) as e:
                if isinstance(e, ValueError) and len(e.args) == 2:
                    reason, detail = e.args
                else:
                    reason, detail = "malformed", repr(e)[:200]
        if reason is None:
            payload = array("h", vals)
            if sys.byteorder != "little":
                payload.byteswap()
            b = payload.tobytes()
            h = hashlib.sha256(b).hexdigest()
            if h in seen:
                reason, detail = "duplicate", "same payload as %s" % seen[h]
            else:
                seen[h] = sid
        rec["status"] = "kept" if reason is None else "excluded"
        rec["reason"], rec["detail"] = reason, detail
        status.append(rec)
        reasons[reason or "kept"] = reasons.get(reason or "kept", 0) + 1
        if reason is not None:
            print("exclude %s: %s (%s)" % (sid, reason, detail))
            continue
        rel = "samples/%s/%s/%s.bin" % (DATASET_ID, SERIES_ID, sid)
        with open(os.path.join(root, rel), "wb") as f:
            f.write(b)
        index_rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "int", "bit_width": 16, "endianness": "little",
            "element_size_bytes": 2, "sample_size_bytes": len(b), "value_count": len(vals),
            "unit": "0.1 m (decimetre) below chart datum; negative = drying height",
            "survey_id": sid, "survey_year": int(s["survey_year"]) if s["survey_year"] else None,
            "min": rec["min"], "max": rec["max"], "distinct": rec["distinct"],
            "foot_lattice_frac": rec["foot_lattice_frac"], "rows_total": rec["rows_total"],
            "rows_inactive": rec["rows_inactive"], "source_url": s["url"],
            "source_size_bytes": int(r["size"]), "source_sha256": r["sha256"], "sha256": h,
        })

    with open(os.path.join(filt_dir, "survey_status.jsonl"), "w") as f:
        for r in status:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    with open(os.path.join(idx_dir, "samples.jsonl"), "w") as f:
        for r in index_rows:
            f.write(json.dumps(r) + "\n")
    tot_v = sum(r["value_count"] for r in index_rows)
    tot_b = sum(r["sample_size_bytes"] for r in index_rows)
    vc = sorted(r["value_count"] for r in index_rows)
    med = (vc[(len(vc) - 1) // 2] + vc[len(vc) // 2]) / 2 if vc else 0
    print("reasons=%s" % json.dumps(reasons, sort_keys=True))
    print("samples=%d values=%d bytes=%d median_values=%s" % (len(index_rows), tot_v, tot_b, med))
    if not index_rows:
        sys.exit("no samples kept")


if __name__ == "__main__":
    main()
