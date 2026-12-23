#!/usr/bin/env python3
"""Independent verifier for the GSE92742 L1000 LXB CL1/RP1ATT uint16 samples.

Deliberately shares no code with l1000_lxb.py: the tarball prefix is walked
with the standard-library `tarfile` streaming reader ('r|gz'), the FCS TEXT
segment is tokenized with a placeholder substitution for doubled delimiters,
DATA offsets come from the TEXT keywords $BEGINDATA/$ENDDATA, and columns are
extracted with array('I') strided slices. The emitted samples must be byte
identical to the re-decoded columns; per-well statistics, the degenerate-well
policy, cross-series alignment and the manifest totals are recomputed.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import sys
import tarfile
import tomllib
import zlib
from array import array
from pathlib import Path

DATASET_ID = "ncbi_geo_gse92742_l1000_flexmap3d_bead_event_adc_u16"
PREFIX_BYTES = 671_088_640
SERIES = {"cl1_classification_adc_u16": "CL1", "rp1att_reporter_adc_u16": "RP1ATT"}
NAMES = ["RID", "DDG", "DBL", "DD", "RP1", "RP1ATT", "CL1", "CL2", "CL3", "AUX1", "TIME"]
LIMIT = 32768
MIN_EVENTS = 10_000
MAX_TOP_SHARE = 0.80
MIN_DISTINCT = {"cl1_classification_adc_u16": 256, "rp1att_reporter_adc_u16": 32}
MIN_SAMPLES_PER_SERIES = 100


def fail(msg: str) -> None:
    print(f"FATAL: {msg}", file=sys.stderr)
    sys.exit(1)


def text_keywords(seg: bytes) -> dict[str, str]:
    d = seg[:1]
    marker = b"\x00\x01ESC\x01\x00"
    body = seg[1:].replace(d + d, marker)
    parts = body.split(d)
    if parts and not parts[-1].strip(b" \0\r\n"):
        parts = parts[:-1]
    if len(parts) % 2:
        raise ValueError("odd TEXT token count")
    parts = [p.replace(marker, d).decode("latin-1").strip() for p in parts]
    return {parts[i].upper(): parts[i + 1] for i in range(0, len(parts), 2)}


def decode(blob: bytes) -> tuple[int, dict[str, array]] | str:
    """Return (tot, {series: array('H')}) or a skip-reason string."""
    if blob[:6] != b"FCS3.0":
        return "not FCS3.0"
    t0, t1 = int(blob[10:18]), int(blob[18:26])
    kw = text_keywords(blob[t0:t1 + 1])
    checks = {"$DATATYPE": "I", "$MODE": "L", "$BYTEORD": "1,2,3,4", "$CYT": "NextGen", "$PAR": "11"}
    for k, v in checks.items():
        if kw.get(k, "").upper() != v.upper():
            return f"{k}={kw.get(k)}"
    if [kw.get(f"$P{i}N", "").upper() for i in range(1, 12)] != NAMES:
        return "parameter names differ"
    if any(kw.get(f"$P{i}B") != "32" for i in range(1, 12)):
        return "PnB != 32"
    if kw.get("$P6R") != str(LIMIT) or kw.get("$P7R") != str(LIMIT):
        return "P6R/P7R != 32768"
    begin, end, tot = int(kw["$BEGINDATA"]), int(kw["$ENDDATA"]), int(kw["$TOT"])
    if end - begin + 1 != tot * 44:
        return "DATA length != TOT*44"
    a = array("I")
    a.frombytes(blob[begin:end + 1])
    if sys.byteorder != "little":
        a.byteswap()
    cols = {}
    for sid, pname in SERIES.items():
        pos = NAMES.index(pname)
        col = a[pos::11]
        if len(col) != tot:
            return "column length mismatch"
        if max(col) >= LIMIT:
            fail(f"{pname} value {max(col)} >= {LIMIT} (width claim broken)")
        cols[sid] = array("H", col)
    return tot, cols


def policy(tot: int, cols: dict[str, array]) -> tuple[str | None, dict]:
    stats = {}
    for sid, col in cols.items():
        c = collections.Counter(col)
        top_v, top_n = c.most_common(1)[0]
        stats[sid] = {"min": min(col), "max": max(col), "distinct": len(c), "top_value": top_v,
                      "top_share": round(top_n / len(col), 6)}
    if tot < MIN_EVENTS:
        return "near_empty", stats
    for sid, st in stats.items():
        if st["top_share"] >= MAX_TOP_SHARE or st["distinct"] < MIN_DISTINCT[sid] or st["min"] == st["max"]:
            return f"degenerate {sid}", stats
    return None, stats


def main() -> int:
    ap = argparse.ArgumentParser()
    for k in ("prefix", "manifest", "samples-dir", "index", "stats", "data-root"):
        ap.add_argument("--" + k, required=True)
    ap.add_argument("--allow-short-prefix", action="store_true", help="testing only")
    args = ap.parse_args()
    data_root = Path(args.data_root)
    prefix = Path(args.prefix)
    if prefix.stat().st_size != PREFIX_BYTES and not args.allow_short_prefix:
        fail(f"prefix size {prefix.stat().st_size} != {PREFIX_BYTES}")

    rows = [json.loads(l) for l in Path(args.index).read_text(encoding="utf-8").splitlines() if l.strip()]
    by_key = {}
    for r in rows:
        if r["dataset_id"] != DATASET_ID or r["series_id"] not in SERIES:
            fail(f"bad index row {r.get('sample_path')}")
        if (r["numeric_kind"], r["bit_width"], r["endianness"], r["element_size_bytes"]) != ("uint", 16, "little", 2):
            fail(f"bad dtype fields in {r['sample_path']}")
        key = (r["series_id"], r["source_member"])
        if key in by_key:
            fail(f"duplicate index row {key}")
        by_key[key] = r

    kept: list[str] = []
    excluded = skipped = 0
    complete = 0
    truncated_at = None
    with open(prefix, "rb") as fh:
        tf = tarfile.open(fileobj=fh, mode="r|gz")
        try:
            for m in tf:
                if not m.isfile():
                    continue
                try:
                    blob = tf.extractfile(m).read()
                except (tarfile.ReadError, EOFError, zlib.error):
                    truncated_at = m.name
                    break
                if len(blob) != m.size:
                    truncated_at = m.name
                    break
                if not m.name.endswith(".lxb"):
                    skipped += 1
                    continue
                complete += 1
                res = decode(blob)
                if isinstance(res, str):
                    skipped += 1
                    if any((sid, m.name) in by_key for sid in SERIES):
                        fail(f"{m.name} skipped by verifier ({res}) but indexed")
                    continue
                tot, cols = res
                reason, stats = policy(tot, cols)
                if reason:
                    excluded += 1
                    if any((sid, m.name) in by_key for sid in SERIES):
                        fail(f"{m.name} is degenerate ({reason}) but indexed")
                    continue
                for sid, col in cols.items():
                    r = by_key.get((sid, m.name))
                    if r is None:
                        fail(f"{m.name} {sid} passes policy but is missing from the index")
                    raw = col.tobytes() if sys.byteorder == "little" else None
                    if raw is None:
                        tmp = array("H", col)
                        tmp.byteswap()
                        raw = tmp.tobytes()
                    path = data_root / r["sample_path"]
                    disk = path.read_bytes()
                    if disk != raw:
                        fail(f"{path} differs from re-decoded {SERIES[sid]} column")
                    if r["value_count"] != tot or r["sample_size_bytes"] != 2 * tot or r["tot_events"] != tot:
                        fail(f"{path}: index counts disagree with $TOT={tot}")
                    if r["sha256"] != hashlib.sha256(raw).hexdigest():
                        fail(f"{path}: index sha256 mismatch")
                    for k, v in stats[sid].items():
                        if r[k] != v:
                            fail(f"{path}: index {k}={r[k]} != recomputed {v}")
                kept.append(m.name)
        except (tarfile.ReadError, EOFError, zlib.error) as exc:
            truncated_at = truncated_at or f"<header: {exc}>"
    if truncated_at is None and not args.allow_short_prefix:
        fail("tar stream did not end in a truncated member; prefix is not the expected truncated range")

    st = json.loads(Path(args.stats).read_text(encoding="utf-8"))
    if st.get("complete_lxb_members") != complete:
        fail(f"complete members: verifier {complete} != build {st.get('complete_lxb_members')}")
    if len(st.get("excluded_degenerate", [])) != excluded or len(st.get("skipped_structural", [])) != skipped:
        fail(f"excluded/skipped verifier {excluded}/{skipped} != build stats")
    if len(rows) != len(kept) * len(SERIES):
        fail(f"index has {len(rows)} rows, verifier expects {len(kept) * len(SERIES)}")
    if len(kept) < MIN_SAMPLES_PER_SERIES and not args.allow_short_prefix:
        fail(f"only {len(kept)} kept wells")
    # Index order must equal archive order, series-interleaved per well.
    expected_order = [(sid, name) for name in kept for sid in SERIES]
    if [(r["series_id"], r["source_member"]) for r in rows] != expected_order:
        fail("index order differs from archive order")

    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    mseries = {s["id"]: s for s in manifest["series"]}
    for sid in SERIES:
        rs = [r for r in rows if r["series_id"] == sid]
        files = sorted((Path(args.samples_dir) / sid).glob("*.bin"))
        if len(files) != len(rs):
            fail(f"{sid}: {len(files)} files on disk vs {len(rs)} index rows")
        total = sum(r["sample_size_bytes"] for r in rs)
        if mseries[sid]["sample_count"] != len(rs) or mseries[sid]["total_size_bytes"] != total:
            fail(f"{sid}: manifest sample_count/total_size_bytes {mseries[sid]['sample_count']}/"
                 f"{mseries[sid]['total_size_bytes']} != realized {len(rs)}/{total}")
        gmax = max(r["max"] for r in rs)
        gmin = min(r["min"] for r in rs)
        if gmin == gmax:
            fail(f"{sid}: constant series")
        vc = sorted(r["value_count"] for r in rs)
        print(f"{sid}: samples={len(rs)} values={sum(vc)} bytes={total} median_values={vc[len(vc)//2]} "
              f"min={gmin} max={gmax}")
    print(f"verify=ok complete_lxb={complete} kept={len(kept)} excluded={excluded} skipped={skipped} "
          f"truncated_member={truncated_at}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
