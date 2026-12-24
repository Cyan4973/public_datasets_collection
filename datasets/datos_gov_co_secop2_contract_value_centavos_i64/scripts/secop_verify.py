#!/usr/bin/env python3
"""Independent verifier for datos_gov_co_secop2_contract_value_centavos_i64.

Re-derives each sample from the local month CSV with its own parser (byte
line splitting on the fixed all-quoted 3-column layout, integer-string
centavos conversion without Decimal), applies the same drop policy as the
builder (sub-centavo digits, int64 overflow; nothing else), and compares the
result byte-for-byte with the emitted sample. Pure stdlib, no network.
"""
import argparse
import hashlib
import json
import os
import struct
import sys
import tomllib
from collections import Counter

DATASET_ID = "datos_gov_co_secop2_contract_value_centavos_i64"
SERIES_ID = "valor_del_contrato_centavos_i64"
HEADER = b'"id_contrato","fecha_de_firma","valor_del_contrato"'
INT64_MIN = -(1 << 63)
INT64_MAX = (1 << 63) - 1
DIGITS = set(b"0123456789")


def fail(msg):
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    sys.exit(1)


def centavos(tok):
    """b'123.45' -> 12345; None for sub-centavo or overflow; fail if malformed."""
    neg = tok.startswith(b"-")
    body = tok[1:] if neg else tok
    if b"." in body:
        ip, fp = body.split(b".", 1)
        if not fp:
            fail(f"malformed value {tok!r}")
    else:
        ip, fp = body, b""
    if not ip or not set(ip) <= DIGITS or not set(fp) <= DIGITS:
        fail(f"malformed value {tok!r}")
    fp = fp.rstrip(b"0")
    if len(fp) > 2:
        return None, "subcentavo"
    v = int(ip) * 100 + (int(fp.ljust(2, b"0")) if fp else 0)
    if neg:
        v = -v
    if v < INT64_MIN or v > INT64_MAX:
        return None, "overflow"
    return v, "ok"


def derive(path, month):
    with open(path, "rb") as fh:
        data = fh.read()
    lines = data.split(b"\n")
    if lines[-1] != b"":
        fail(f"{path}: not newline-terminated")
    lines = lines[:-1]
    if lines[0] != HEADER:
        fail(f"{path}: header {lines[0][:80]!r}")
    vals, drops, ids = [], Counter(), set()
    prev = b""
    mon = month.encode()
    for ln in lines[1:]:
        if not (ln.startswith(b'"') and ln.endswith(b'"')):
            fail(f"{path}: unquoted line {ln[:80]!r}")
        parts = ln[1:-1].split(b'","')
        if len(parts) != 3:
            fail(f"{path}: {len(parts)} fields in {ln[:80]!r}")
        rid, ts, tok = parts
        if not rid or rid in ids:
            fail(f"{path}: empty or duplicate id {rid!r}")
        ids.add(rid)
        if len(ts) != 23 or ts[:7] != mon or ts[10:11] != b"T":
            fail(f"{path}: timestamp {ts!r} outside {month}")
        if ts < prev:
            fail(f"{path}: order violation at {rid!r}")
        prev = ts
        if not tok:
            fail(f"{path}: empty value for {rid!r}")
        v, why = centavos(tok)
        if v is None:
            drops[why] += 1
        else:
            vals.append(v)
    return vals, drops, len(lines) - 1, data


def main():
    ap = argparse.ArgumentParser()
    for a in ("--resources", "--downloads", "--samples-dir", "--index", "--manifest", "--data-root"):
        ap.add_argument(a, required=True)
    a = ap.parse_args()

    months = [ln.split("\t") for ln in open(a.resources, encoding="utf-8").read().splitlines()[1:] if ln.strip()]
    idx = [json.loads(ln) for ln in open(a.index, encoding="utf-8") if ln.strip()]
    if len(idx) != len(months):
        fail(f"index has {len(idx)} rows, resources list {len(months)} months")
    sdir = os.path.join(a.samples_dir, SERIES_ID)
    on_disk = sorted(f for f in os.listdir(sdir) if f.endswith(".bin"))
    if len(on_disk) != len(months):
        fail(f"{len(on_disk)} sample files on disk, expected {len(months)}")

    tot_vals = tot_bytes = tot_drop_sub = tot_drop_ovf = 0
    tot_zero = tot_hi32 = 0
    counts = []
    for (month, _pinned), row in zip(months, idx):
        stem = "secop2_" + month.replace("-", "")
        csv_path = os.path.join(a.downloads, "months", stem + ".csv")
        prov = json.load(open(os.path.join(a.downloads, "provenance", month + ".json"), encoding="utf-8"))
        vals, drops, nrows, raw = derive(csv_path, month)
        if hashlib.sha256(raw).hexdigest() != prov["sha256"]:
            fail(f"{month}: CSV sha256 differs from provenance")
        if not (nrows == prov["fetched_rows"] == prov["server_count"]):
            fail(f"{month}: rows {nrows} vs provenance fetched {prov['fetched_rows']} / server {prov['server_count']}")
        if nrows < 1000:
            fail(f"{month}: {nrows} source rows < 1000")
        rel = os.path.join("samples", DATASET_ID, SERIES_ID, stem + ".bin")
        expect = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "int", "bit_width": 64, "endianness": "little",
            "element_size_bytes": 8, "sample_size_bytes": 8 * len(vals), "value_count": len(vals),
            "signing_month": month, "source_rows": nrows,
            "dropped_subcentavo": drops["subcentavo"], "dropped_int64_overflow": drops["overflow"],
            "min": min(vals), "max": max(vals),
        }
        for k, v in expect.items():
            if row.get(k) != v:
                fail(f"{month}: index {k}={row.get(k)!r}, expected {v!r}")
        blob = struct.pack("<%dq" % len(vals), *vals)
        with open(os.path.join(a.data_root, rel), "rb") as fh:
            got = fh.read()
        if got != blob:
            fail(f"{month}: sample bytes differ from independent re-derivation")
        n = len(vals)
        c = Counter(vals)
        mode_v, mode_n = c.most_common(1)[0]
        if n < 1000:
            fail(f"{month}: {n} values < 1000")
        if len(c) < 0.05 * n:
            fail(f"{month}: only {len(c)} distinct values of {n}")
        if mode_n > 0.5 * n:
            fail(f"{month}: value {mode_v} fills {mode_n / n:.1%}")
        tot_vals += n
        tot_bytes += len(got)
        tot_drop_sub += drops["subcentavo"]
        tot_drop_ovf += drops["overflow"]
        tot_zero += c.get(0, 0)
        tot_hi32 += sum(1 for v in vals if abs(v) >= 1 << 32)
        counts.append(n)
        print(f"ok {month}: values={n} distinct={len(c)} mode={mode_v}x{mode_n} "
              f"drops={dict(drops)} min={min(vals)} max={max(vals)}")

    if tot_hi32 < 0.10 * tot_vals:
        fail(f"only {tot_hi32} of {tot_vals} values use the upper 32 bits")
    if tot_drop_sub + tot_drop_ovf > 0.001 * tot_vals:
        fail(f"dropped {tot_drop_sub + tot_drop_ovf} rows, more than 0.1% of values")

    man = tomllib.loads(open(a.manifest, encoding="utf-8").read())
    prim = [s for s in man["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != SERIES_ID:
        fail("manifest must declare exactly the one primary series")
    s = prim[0]
    if s["sample_count"] != len(counts) or s["total_size_bytes"] != tot_bytes:
        fail(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
             f"!= realized {len(counts)}/{tot_bytes}")
    counts.sort()
    print(f"VERIFY OK samples={len(counts)} values={tot_vals} bytes={tot_bytes} "
          f"median_values={counts[len(counts) // 2]} dropped_subcentavo={tot_drop_sub} "
          f"dropped_overflow={tot_drop_ovf} zeros={tot_zero} ({tot_zero / tot_vals:.3%}) "
          f"abs>=2^32={tot_hi32 / tot_vals:.1%}")


if __name__ == "__main__":
    main()
