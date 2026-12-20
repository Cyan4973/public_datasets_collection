"""Independent re-derivation and checks for usdot_amcd_bsm_heading_speed_codes_u16.

Usage: verify.py <DATA_ROOT> <RECIPE_DIR> [--quick]

Independent of build.py: a hand-rolled CSV line splitter instead of the csv
module; relay-copy collapse by a different algorithm (bucket rows by Part-I
payload key, walk each bucket's time-sorted receptions with a last-kept
timestamp and drop receptions < DEDUP_WINDOW_MS after it, then merge the kept
rows and re-sort by (time_received, :id)) instead of build's trailing-window
scan; per-record source/relay/missing/sentinel counts must match
build_stats.json; and exact decimal lattice arithmetic (decimal.Decimal remainder == 0) on top of
the float |error| < 1e-6 check. Same missing-value policy: empty fields and
J2735 'unavailable' codes drop the message from both series; off-lattice or
out-of-range values and degenerate records (>= 80 % mode share, < 64
distinct, < 1000 messages) drop the record.
Then checks the index, file sizes, SHA-256, stored-uint16 min/max, heading
< 28800, speed < 8191, heading/speed pairing, non-constancy and the manifest
sample_count / total_size_bytes. --quick skips the CSV re-derivation.
"""

import collections
import decimal
import hashlib
import json
import os
import struct
import sys
import tomllib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pins  # noqa: E402

D_HSTEP = decimal.Decimal(pins.HEADING_STEP)
D_SSTEP = decimal.Decimal(pins.SPEED_STEP)
INDEX_KEYS = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
              "element_size_bytes", "sample_size_bytes", "value_count"]

errors = []


def err(msg: str) -> None:
    errors.append(msg)
    print(f"ERROR: {msg}")


def split_line(line: str) -> list:
    """Hand-rolled CSV line splitter (quoted or bare fields, "" escapes)."""
    line = line.rstrip("\r\n")
    out, i, n = [], 0, len(line)
    while True:
        if i < n and line[i] == '"':
            i += 1
            buf = []
            while True:
                j = line.find('"', i)
                if j < 0:
                    raise ValueError(f"unterminated quote in {line[:80]!r}")
                buf.append(line[i:j])
                if j + 1 < n and line[j + 1] == '"':
                    buf.append('"')
                    i = j + 2
                    continue
                i = j + 1
                break
            out.append("".join(buf))
        else:
            j = line.find(",", i)
            j = n if j < 0 else j
            out.append(line[i:j])
            i = j
        if i >= n:
            return out
        if line[i] != ",":
            raise ValueError(f"junk after field in {line[:80]!r}")
        i += 1


def code_of(text: str, step: decimal.Decimal):
    """Return (code, on_lattice) using exact decimal arithmetic."""
    d = decimal.Decimal(text)
    q = d / step
    code = int(q.to_integral_value(rounding=decimal.ROUND_HALF_EVEN))
    exact = (d % step) == 0
    fq = float(text) / float(step)
    return code, exact and abs(fq - code) < pins.LATTICE_TOL


def rederive(path: str, obu: int, test: int):
    """Return (heading_codes, speed_codes, stats) or (None, None, reason)."""
    nf = len(pins.CSV_FIELDS)
    i_id, i_obu, i_test, i_t = 0, 1, 2, 3
    assert pins.CSV_FIELDS[:4] == [":id", "obu_id", "test_no", "time_received"]
    i_s, i_h = pins.CSV_FIELDS.index("speed"), pins.CSV_FIELDS.index("heading")
    payload_idx = [pins.CSV_FIELDS.index(f) for f in pins.PAYLOAD_FIELDS]
    # Bucket receptions by payload key.
    buckets = collections.defaultdict(list)
    nrows = 0
    with open(path, encoding="utf-8") as fh:
        header = split_line(fh.readline())
        if header != pins.CSV_FIELDS:
            return None, None, f"header {header}"
        for line in fh:
            if not line.strip():
                continue
            f = split_line(line)
            if len(f) != nf or f[i_obu] != str(obu) or f[i_test] != str(test):
                return None, None, f"bad row {line[:80]!r}"
            nrows += 1
            buckets["\x1f".join(f[k] for k in payload_idx)].append((int(f[i_t]), f[i_id], f[i_s], f[i_h]))
    # Walk each key's receptions in time order with a last-kept timestamp.
    kept = []
    for recs in buckets.values():
        recs.sort()
        last_kept = None
        for rec in recs:
            if last_kept is not None and rec[0] - last_kept < pins.DEDUP_WINDOW_MS:
                continue
            last_kept = rec[0]
            kept.append(rec)
    kept.sort()  # merge: (time_received, :id)
    dups = nrows - len(kept)
    heading, speed = [], []
    missing = sentinel = 0
    for _t, _rid, s_txt, h_txt in kept:
        if not s_txt or not h_txt:
            missing += 1
            continue
        h, h_ok = code_of(h_txt, D_HSTEP)
        s, s_ok = code_of(s_txt, D_SSTEP)
        if not (h_ok and s_ok):
            return None, None, f"off-lattice heading={h_txt} speed={s_txt}"
        if h < 0 or h > pins.HEADING_UNAVAILABLE or s < 0 or s > pins.SPEED_UNAVAILABLE:
            return None, None, f"out of range heading={h} speed={s}"
        if h == pins.HEADING_UNAVAILABLE or s == pins.SPEED_UNAVAILABLE:
            sentinel += 1
            continue
        heading.append(h)
        speed.append(s)
    n = len(heading)
    if n < pins.MIN_MESSAGES:
        return None, None, f"only {n} messages"
    for name, vals in (("heading", heading), ("speed", speed)):
        c = collections.Counter(vals)
        if max(c.values()) * 1.0 / n >= pins.MAX_MODE_SHARE:
            return None, None, f"{name} mode share >= {pins.MAX_MODE_SHARE}"
        if len(c) < pins.MIN_DISTINCT:
            return None, None, f"{name} distinct {len(c)} < {pins.MIN_DISTINCT}"
    return heading, speed, {"rows": nrows, "dups": dups, "missing": missing, "sentinel": sentinel}


def main() -> None:
    data_root, recipe_dir = sys.argv[1], sys.argv[2]
    quick = "--quick" in sys.argv[3:]
    did = pins.DATASET_ID
    with open(os.path.join(recipe_dir, "manifest.toml"), "rb") as fh:
        manifest = tomllib.load(fh)
    mseries = {s["id"]: s for s in manifest.get("series", [])}
    index_path = os.path.join(data_root, "index", did, "samples.jsonl")
    rows = [json.loads(line) for line in open(index_path, encoding="utf-8") if line.strip()]
    by_key = {}
    totals = collections.defaultdict(lambda: [0, 0])
    for r in rows:
        for k in INDEX_KEYS:
            if k not in r:
                err(f"index row missing {k}: {r.get('sample_path')}")
        if r["dataset_id"] != did or r["numeric_kind"] != "uint" or r["bit_width"] != 16 \
                or r["endianness"] != "little" or r["element_size_bytes"] != 2:
            err(f"index row type fields wrong: {r['sample_path']}")
        if r["series_id"] not in mseries:
            err(f"series {r['series_id']} not in manifest")
            continue
        path = os.path.join(data_root, r["sample_path"])
        raw = open(path, "rb").read()
        if len(raw) != r["sample_size_bytes"] or len(raw) != 2 * r["value_count"]:
            err(f"size mismatch {r['sample_path']}")
        if hashlib.sha256(raw).hexdigest() != r.get("sha256"):
            err(f"sha256 mismatch {r['sample_path']}")
        vals = struct.unpack(f"<{len(raw) // 2}H", raw)
        if min(vals) != r.get("min") or max(vals) != r.get("max"):
            err(f"min/max mismatch {r['sample_path']}")
        if min(vals) == max(vals):
            err(f"constant sample {r['sample_path']}")
        limit = pins.HEADING_UNAVAILABLE if r["source_field"] == "heading" else pins.SPEED_UNAVAILABLE
        if max(vals) >= limit:
            err(f"{r['sample_path']}: value {max(vals)} >= unavailable code {limit}")
        if r["value_count"] < pins.MIN_MESSAGES:
            err(f"{r['sample_path']}: below {pins.MIN_MESSAGES} values")
        expected_rel = f"samples/{did}/{r['series_id']}/{pins.sample_stem(r['obu_id'], r['test_no'])}.bin"
        if r["sample_path"] != expected_rel:
            err(f"unexpected sample path {r['sample_path']}")
        by_key[(r["series_id"], r["obu_id"], r["test_no"])] = (r, raw)
        totals[r["series_id"]][0] += 1
        totals[r["series_id"]][1] += len(raw)

    for sid, s in mseries.items():
        cnt, size = totals.get(sid, [0, 0])
        if s.get("sample_count") != cnt or s.get("total_size_bytes") != size:
            err(f"manifest {sid}: sample_count/total_size_bytes {s.get('sample_count')}/{s.get('total_size_bytes')} "
                f"!= realized {cnt}/{size}")
    # pairing: every record present in both series with the same message count
    recs = {(o, t) for (_, o, t) in by_key}
    for o, t in sorted(recs):
        a = by_key.get(("bsm_heading_code_u16", o, t))
        b = by_key.get(("bsm_speed_code_u16", o, t))
        if not a or not b or a[0]["value_count"] != b[0]["value_count"]:
            err(f"obu {o} test {t}: heading/speed not paired")
    for sid in mseries:
        files = os.listdir(os.path.join(data_root, "samples", did, sid))
        if len(files) != totals[sid][0]:
            err(f"{sid}: {len(files)} files on disk vs {totals[sid][0]} indexed")

    if not quick:
        dl = os.path.join(data_root, "downloads", did)
        kept = 0
        relay_total = 0
        with open(os.path.join(data_root, "filtered", did, "build_stats.json"), encoding="utf-8") as fh:
            build_stats = {(r["obu_id"], r["test_no"]): r for r in json.load(fh)["records"]}
        for obu, test, n in pins.GROUPS:
            heading, speed, info = rederive(os.path.join(dl, pins.csv_name(obu, test)), obu, test)
            hk = ("bsm_heading_code_u16", obu, test)
            sk = ("bsm_speed_code_u16", obu, test)
            if heading is None:
                if hk in by_key or sk in by_key:
                    err(f"obu {obu} test {test}: verify rejects ({info}) but build kept it")
                else:
                    print(f"rejected (agrees with build) obu {obu} test {test}: {info}")
                continue
            if info["rows"] != n:
                err(f"obu {obu} test {test}: {info['rows']} rows vs pinned {n}")
            bs = build_stats.get((obu, test))
            if bs is None or bs["relay_copies_dropped"] != info["dups"] or bs["source_rows"] != info["rows"] \
                    or bs["missing_dropped"] != info["missing"] or bs["sentinel_dropped"] != info["sentinel"]:
                err(f"obu {obu} test {test}: build_stats {bs and {k: bs[k] for k in ('source_rows', 'relay_copies_dropped', 'missing_dropped', 'sentinel_dropped')}} != verify {info}")
            relay_total += info["dups"]
            for key, vals in ((hk, heading), (sk, speed)):
                if key not in by_key:
                    err(f"{key}: verify keeps it but build did not")
                    continue
                if struct.pack(f"<{len(vals)}H", *vals) != by_key[key][1]:
                    err(f"{key}: re-derived bytes differ")
            kept += 1
        print(f"re-derived {kept} records from CSV ({relay_total} relay copies collapsed, window {pins.DEDUP_WINDOW_MS} ms)")

    if errors:
        sys.exit(f"verify FAILED with {len(errors)} errors")
    print(f"verify ok: {len(rows)} samples, " + ", ".join(f"{k}={v[0]} files/{v[1]} bytes" for k, v in sorted(totals.items())))


if __name__ == "__main__":
    main()
