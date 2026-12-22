"""Independently re-derive and check the LaneDistanceLeft int16 samples.

Usage: verify.py DATA_ROOT RECIPE_DIR [--quick]

Independent of build.py: integer-exact decimal lattice arithmetic (no float
round), grouping keyed on the raw 'Device,Trip' text prefix, set-based exact
duplicate removal, its own drop-rule code, then byte-for-byte comparison with
every sample file. Also checks the index fields, SHA-256, stored min/max,
code range, non-degeneracy, build_stats agreement and manifest totals.
--quick skips the re-derivation from the source member.
"""
import array
import hashlib
import json
import os
import sys
import tomllib
import zlib
from decimal import Decimal, ROUND_HALF_UP

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pins  # noqa: E402
import spmdzip  # noqa: E402


def fail(msg):
    raise SystemExit(f"VERIFY FAIL: {msg}")


def code_of(s):
    """Exact lattice code of a decimal text value; None if off-lattice."""
    if b"E" in s or b"e" in s:
        x = Decimal(s.decode("ascii"))
        k = int((x * pins.SCALE).to_integral_value(rounding=ROUND_HALF_UP))
        return k if abs(Decimal(k) / pins.SCALE - x) < Decimal("0.000002") else None
    neg = s.startswith(b"-")
    if neg or s.startswith(b"+"):
        s = s[1:]
    ip, _, fp = s.partition(b".")
    d = len(fp)
    n = int(ip or b"0") * 10 ** d + (int(fp) if fp else 0)
    p = 10 ** d
    k = (2 * n * pins.SCALE + p) // (2 * p)          # round half up of n*256/p
    if abs(n * pins.SCALE - k * p) * 1_000_000 >= 2 * pins.SCALE * p:   # |x-k/256| < 2e-6
        return None
    return -k if neg else k


def rederive(lines):
    it = iter(lines)
    head = next(it)
    if head[:3] == b"\xef\xbb\xbf":
        head = head[3:]
    if head != pins.CSV_HEADER.encode():
        fail("CSV header mismatch")
    groups = {}
    rows = missing = outside = 0
    for ln in it:
        if not ln:
            continue
        c1 = ln.index(b",")
        c2 = ln.index(b",", c1 + 1)
        c3 = ln.index(b",", c2 + 1)
        c4 = ln.index(b",", c3 + 1)
        if ln.count(b",") != pins.N_FIELDS - 1:
            fail(f"field count in {ln[:120]!r}")
        rows += 1
        val = ln[c3 + 1:c4]
        if not val:
            missing += 1
            continue
        k = code_of(val)
        if k is None:
            fail(f"off-lattice value {val!r}")
        if not pins.CODE_MIN <= k <= pins.CODE_MAX:
            fail(f"code {k} out of range")
        if not pins.NOMINAL_MIN <= k <= pins.NOMINAL_MAX:
            outside += 1
        t = int(ln[c2 + 1:c3])
        g = groups.get(ln[:c2])
        if g is None:
            g = groups[ln[:c2]] = (array.array("q"), array.array("I"))
        g[0].append((t << 16) | (k & 0xFFFF))
        g[1].append(zlib.crc32(ln))
    out = {}
    dup_exact = 0
    conflict_trips = 0
    for prefix, (keys, crcs) in groups.items():
        a, b = prefix.split(b",")
        tk = (int(a), int(b))
        if tk in out:
            fail(f"two text prefixes map to {tk}")
        uniq = sorted(set(zip(keys, crcs)))
        dup_exact += len(keys) - len(uniq)
        ts = [kk >> 16 for kk, _ in uniq]
        if len(set(ts)) != len(ts):
            conflict_trips += 1
            out[tk] = None
            continue
        vals = []
        for kk, _ in uniq:
            v = kk & 0xFFFF
            vals.append(v - 0x10000 if v >= 0x8000 else v)
        out[tk] = vals
    return out, {"rows": rows, "rows_missing_left": missing, "rows_outside_nominal_range": outside, "rows_exact_duplicate_dropped": dup_exact,
                 "trips_total": len(groups), "trips_dropped_conflicting_duplicate_time": conflict_trips}


def keep(vals):
    n = len(vals)
    if n < pins.MIN_VALUES:
        return False
    freq = {}
    for v in vals:
        freq[v] = freq.get(v, 0) + 1
    if 100 * freq.get(pins.HOLD_CODE, 0) >= pins.MAX_HOLD_PCT * n:
        return False
    if 100 * max(freq.values()) >= pins.MAX_MODE_PCT * n:
        return False
    return len(freq) >= pins.MIN_DISTINCT


def main():
    data_root, recipe_dir = sys.argv[1], sys.argv[2]
    quick = "--quick" in sys.argv[3:]
    idx_path = os.path.join(data_root, "index", pins.DATASET_ID, "samples.jsonl")
    rows = [json.loads(x) for x in open(idx_path)]
    if not rows:
        fail("empty index")
    if [r["sample_path"] for r in rows] != sorted(r["sample_path"] for r in rows):
        fail("index not sorted by sample_path")
    total_bytes = 0
    stored = {}
    for r in rows:
        for k, v in (("dataset_id", pins.DATASET_ID), ("series_id", pins.SERIES_ID), ("numeric_kind", "int"),
                     ("bit_width", 16), ("endianness", "little"), ("element_size_bytes", 2)):
            if r.get(k) != v:
                fail(f"{r['sample_path']}: {k}={r.get(k)!r}")
        path = os.path.join(data_root, r["sample_path"])
        raw = open(path, "rb").read()
        if len(raw) != r["sample_size_bytes"] or len(raw) != 2 * r["value_count"]:
            fail(f"{path}: size mismatch")
        if hashlib.sha256(raw).hexdigest() != r["sha256"]:
            fail(f"{path}: sha256 mismatch")
        a = array.array("h")
        a.frombytes(raw)
        if sys.byteorder != "little":
            a.byteswap()
        if min(a) != r["min"] or max(a) != r["max"]:
            fail(f"{path}: stored min/max mismatch")
        if min(a) < pins.CODE_MIN or max(a) > pins.CODE_MAX:
            fail(f"{path}: code out of range")
        if not keep(list(a)):
            fail(f"{path}: violates drop rules (short/hold/mode/distinct)")
        want = f"samples/{pins.DATASET_ID}/{pins.SERIES_ID}/dev{r['device']:05d}_trip{r['trip']:05d}.bin"
        if r["sample_path"] != want:
            fail(f"bad path {r['sample_path']}")
        stored[(r["device"], r["trip"])] = raw
        total_bytes += len(raw)
    on_disk = set()
    sdir = os.path.join(data_root, "samples", pins.DATASET_ID)
    for dp, _dn, fn in os.walk(sdir):
        for f in fn:
            on_disk.add(os.path.relpath(os.path.join(dp, f), data_root))
    if on_disk != {r["sample_path"] for r in rows}:
        fail("sample directory does not match index (stray or missing files)")

    man = tomllib.load(open(os.path.join(recipe_dir, "manifest.toml"), "rb"))
    ser = [s for s in man["series"] if s["id"] == pins.SERIES_ID]
    if len(ser) != 1:
        fail("manifest series missing")
    if ser[0]["sample_count"] != len(rows) or ser[0]["total_size_bytes"] != total_bytes:
        fail(f"manifest totals {ser[0]['sample_count']}/{ser[0]['total_size_bytes']} != realized "
             f"{len(rows)}/{total_bytes}")
    print(f"index/files OK: {len(rows)} samples, {total_bytes} bytes")

    if quick:
        print("quick mode: skipped re-derivation")
        return
    member = os.path.join(data_root, "downloads", pins.DATASET_ID, pins.LANE_FILE)
    trips, st = rederive(spmdzip.iter_lines(member, spmdzip.real_spec()))
    expect = {}
    for tk, vals in trips.items():
        if vals is not None and keep(vals):
            a = array.array("h", vals)
            if sys.byteorder != "little":
                a.byteswap()
            expect[tk] = a.tobytes()
    if set(expect) != set(stored):
        fail(f"record set differs: {len(set(expect) - set(stored))} missing, "
             f"{len(set(stored) - set(expect))} extra")
    for tk, raw in expect.items():
        if stored[tk] != raw:
            fail(f"bytes differ for device/trip {tk}")
    bs = json.load(open(os.path.join(data_root, "filtered", pins.DATASET_ID, "build_stats.json")))
    for k, v in st.items():
        if bs.get(k, 0) != v:
            fail(f"build_stats {k}={bs.get(k)} != re-derived {v}")
    print(f"re-derivation OK: {json.dumps(st, sort_keys=True)}")


if __name__ == "__main__":
    main()
