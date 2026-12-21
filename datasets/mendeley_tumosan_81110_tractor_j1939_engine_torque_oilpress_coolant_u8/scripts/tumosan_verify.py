"""Verify: independent re-derivation (stdlib zipfile + string-arithmetic parser).

Shares only the pinned constants with the build. Re-reads every FIELD member
through zipfile (CRC checked by zipfile), parses decimals without Decimal or
float, re-derives every code, byte-compares every sample, recomputes every
index statistic and checks the manifest totals.
"""
import collections
import json
import os
import sys
import tomllib
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tumosan_pins as P  # noqa: E402

DATA_ROOT = os.environ["DATA_ROOT"]
DOWNLOAD_DIR = os.environ["DOWNLOAD_DIR"]
SAMPLES_DIR = os.environ["SAMPLES_DIR"]
INDEX_DIR = os.environ["INDEX_DIR"]
RECIPE_DIR = os.environ["RECIPE_DIR"]


class Bad(Exception):
    pass


def fixed_int(s):
    """'-12.00' -> -12; anything with a non-zero fraction or odd syntax is fatal."""
    neg = s.startswith("-")
    body = s[1:] if neg else s
    whole, dot, frac = body.partition(".")
    if not whole.isdigit() or not whole.isascii() or (dot and not (frac.isdigit() and set(frac) == {"0"})):
        raise Bad("not an exact integer: %r" % s)
    v = int(whole)
    return -v if neg else v


def torque_b(s):
    v = fixed_int(s)
    if v < -125 or v > 125:
        raise Bad("torque out of range %r" % s)
    return v + 125


def oil_b(s):
    v = fixed_int(s)
    q, r = divmod(v, 4)
    if r or v < 0 or v > 1000:
        raise Bad("oil pressure off the 4 kPa lattice %r" % s)
    return q


CONV_B = {"ActualEngine_PercTorque": torque_b, "EngOilPress": oil_b}


def derive(zf, fid):
    _crc, _cs, us, _off, nrows, impl = P.FIELDS[fid]
    info = zf.getinfo(P.field_member(fid))
    if info.file_size != us or info.CRC != P.FIELDS[fid][0]:
        raise Bad("FIELD_%d zip info mismatch" % fid)
    raw = zf.read(info)  # zipfile verifies the CRC
    rows = raw.decode("utf-8").splitlines()
    head = rows[0].split("\t")
    if head != P.HEADER:
        raise Bad("FIELD_%d header" % fid)
    ti, ki = head.index("time_ms"), head.index("KeypadButton")
    cols = {c: head.index(c) for c in CONV_B}
    out = {c: [] for c in CONV_B}
    t_prev = -100
    for r in rows[1:]:
        f = r.split("\t")
        if len(f) != 18:
            raise Bad("FIELD_%d ragged row" % fid)
        t = int(f[ti])
        if t - t_prev != 100:
            raise Bad("FIELD_%d time step %d at %d" % (fid, t - t_prev, t))
        t_prev = t
        if f[ki] != P.KEYPAD[impl]:
            raise Bad("FIELD_%d KeypadButton %r" % (fid, f[ki]))
        for c, fn in CONV_B.items():
            out[c].append(fn(f[cols[c]]))
    if len(rows) - 1 != nrows:
        raise Bad("FIELD_%d rows %d != %d" % (fid, len(rows) - 1, nrows))
    return {c: bytes(v) for c, v in out.items()}


def main():
    zpath = os.path.join(DOWNLOAD_DIR, P.ZIP_NAME)
    if os.path.getsize(zpath) != P.ZIP_SIZE:
        raise Bad("zip size")
    expected = {}
    with zipfile.ZipFile(zpath) as zf:
        if len(zf.infolist()) != P.ZIP_ENTRIES:
            raise Bad("zip entry count")
        dbc = zf.read(P.PREFIX + "tumosan_1_8_8_3.dbc").decode("latin-1")
        for line in P.DBC_LINES.values():
            if line not in dbc:
                raise Bad("DBC line missing: " + line)
        for fid in sorted(P.FIELDS):
            cols = derive(zf, fid)
            for sid, col in P.SERIES.items():
                expected[(sid, fid)] = cols[col]

    with open(os.path.join(INDEX_DIR, "samples.jsonl")) as f:
        index = [json.loads(line) for line in f]
    if len(index) != len(expected):
        raise Bad("index rows %d != %d" % (len(index), len(expected)))
    seen_keys, seen_bytes = set(), set()
    for row in index:
        key = (row["series_id"], row["field_id"])
        if key not in expected or key in seen_keys:
            raise Bad("unexpected index row %r" % (key,))
        seen_keys.add(key)
        rel = os.path.join("samples", P.DATASET_ID, key[0], P.sample_name(key[1]))
        if row["sample_path"] != rel:
            raise Bad("sample_path %r" % row["sample_path"])
        with open(os.path.join(DATA_ROOT, rel), "rb") as f:
            got = f.read()
        want = expected[key]
        if got != want:
            raise Bad("sample bytes differ: %s" % rel)
        if want in seen_bytes:
            raise Bad("duplicate sample %s" % rel)
        seen_bytes.add(want)
        fixed = dict(dataset_id=P.DATASET_ID, numeric_kind="uint", bit_width=8,
                     endianness="little", element_size_bytes=1,
                     sample_size_bytes=len(want), value_count=len(want))
        for k, v in fixed.items():
            if row.get(k) != v:
                raise Bad("index %s %s=%r" % (rel, k, row.get(k)))
        cnt = collections.Counter(want)
        mc, mn = max(cnt.items(), key=lambda kv: (kv[1], -kv[0]))
        changes = sum(1 for a, b in zip(want, want[1:]) if a != b)
        st = dict(min=min(want), max=max(want), distinct=len(cnt),
                  modal_fraction=round(mn / len(want), 6),
                  mean_run_length=round(len(want) / (changes + 1), 4))
        for k, v in st.items():
            if row.get(k) != v:
                raise Bad("index %s stat %s=%r recomputed %r" % (rel, k, row.get(k), v))
        if len(cnt) < P.MIN_DISTINCT[key[0]] or mn / len(want) > P.MAX_MODAL_FRACTION:
            raise Bad("degenerate sample %s" % rel)
        print("ok %s values=%d distinct=%d modal=%.3f" % (rel, len(want), len(cnt), mn / len(want)))

    for sid in P.SERIES:
        on_disk = sorted(os.listdir(os.path.join(SAMPLES_DIR, sid)))
        if on_disk != sorted(P.sample_name(fid) for fid in P.FIELDS):
            raise Bad("unexpected files in %s: %r" % (sid, on_disk))

    with open(os.path.join(RECIPE_DIR, "manifest.toml"), "rb") as f:
        man = tomllib.load(f)
    if man["dataset_id"] != P.DATASET_ID:
        raise Bad("manifest dataset_id")
    mseries = {s["id"]: s for s in man["series"]}
    if set(mseries) != set(P.SERIES):
        raise Bad("manifest series %r" % sorted(mseries))
    for sid in P.SERIES:
        n = sum(1 for k in expected if k[0] == sid)
        b = sum(len(v) for k, v in expected.items() if k[0] == sid)
        s = mseries[sid]
        if (s["sample_count"], s["total_size_bytes"]) != (n, b):
            raise Bad("manifest %s counts %r != %r" % (sid, (s["sample_count"], s["total_size_bytes"]), (n, b)))
        if (s["numeric_kind"], s["bit_width"], s["role"]) != ("uint", 8, "primary"):
            raise Bad("manifest %s type/role" % sid)
    total = sum(len(v) for v in expected.values())
    print("verify ok: samples=%d total_bytes=%d" % (len(expected), total))


if __name__ == "__main__":
    try:
        main()
    except (Bad, KeyError, ValueError) as e:
        sys.exit("VERIFY FAILED: %s" % e)
