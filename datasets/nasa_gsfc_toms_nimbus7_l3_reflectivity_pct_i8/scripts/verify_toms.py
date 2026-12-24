#!/usr/bin/env python3
"""Independent verifier for nasa_gsfc_toms_nimbus7_l3_reflectivity_pct_i8.

Re-derives every sample from the downloaded ASCII grid with a separate decoder
(per-band 864-character field strip, digit-by-digit I3 decode), applies the same
missing-value policy (999 -> -128; source codes -99..998; drop days holding any code
> 127 (not int8-representable); drop days with fill >= 80%),
and checks samples byte-for-byte, the index, manifest totals, scope and degeneracy.
Usage: verify_toms.py <data_root> <manifest.toml> <plan.tsv>
"""
import hashlib
import json
import os
import sys
import tomllib

DATASET_ID = "nasa_gsfc_toms_nimbus7_l3_reflectivity_pct_i8"
SERIES_ID = "ler_360nm_pct_i8"
ROWS, COLS = 180, 288
N = ROWS * COLS
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()


def fail(msg):
    print("VERIFY FAIL: " + msg, file=sys.stderr)
    sys.exit(1)


def i3(field):
    """Decode a right-justified Fortran I3 field without int()/strip shortcuts."""
    if len(field) != 3 or field[2] not in "0123456789":
        raise ValueError(field)
    sign, val, seen = 1, 0, False
    for ch in field:
        if ch == " ":
            if seen:
                raise ValueError(field)
        elif ch == "-":
            if seen or sign < 0:
                raise ValueError(field)
            sign = -1
        elif "0" <= ch <= "9":
            seen = True
            val = val * 10 + (ord(ch) - 48)
        else:
            raise ValueError(field)
    return sign * val


def decode(path, date):
    raw = open(path, "rb").read()
    if len(raw) != 162783:
        fail("%s size %d" % (path, len(raw)))
    txt = raw.decode("ascii")
    hdr, rest = txt.split("\n", 3)[:3], txt.split("\n", 3)[3]
    h0 = hdr[0]
    for token in ("NIMBUS-7/TOMS", "REFLECT", "GEN:04.119", " V8 "):
        if token not in h0:
            fail("%s header lacks %r" % (path, token))
    y, m, d = int(date[:4]), int(date[4:6]), int(date[6:])
    if ("%s %2d, %04d" % (MONTHS[m - 1], d, y)) not in h0:
        fail("%s header date does not match %s" % (path, date))
    if "288 bins" not in hdr[1] or "179.375 W to 179.375 E" not in hdr[1] or "1.25 degree" not in hdr[1]:
        fail("%s longitude header" % path)
    if "180 bins" not in hdr[2] or "89.5   S to  89.5   N" not in hdr[2] or "1.00 degree" not in hdr[2]:
        fail("%s latitude header" % path)
    lines = rest.split("\n")
    if lines[-1] == "":
        lines = lines[:-1]
    if len(lines) != ROWS * 12:
        fail("%s data line count %d" % (path, len(lines)))
    vals = []
    for b in range(ROWS):
        chunk = lines[12 * b:12 * b + 12]
        last = chunk[11]
        label = last[40:].split("=")
        if len(label) != 2 or label[0].strip() != "lat" or float(label[1]) != -89.5 + b:
            fail("%s band %d label %r" % (path, b, last[40:]))
        strip = "".join(l[1:] for l in chunk[:11]) + last[1:40]
        if len(strip) != 864 or any(l[:1] != " " for l in chunk):
            fail("%s band %d geometry" % (path, b))
        try:
            vals.extend(i3(strip[k:k + 3]) for k in range(0, 864, 3))
        except ValueError as e:
            fail("%s band %d bad field %r" % (path, b, str(e)))
    if len(vals) != N:
        fail("%s value count %d" % (path, len(vals)))
    out = bytearray()
    nfill = 0
    nover = 0
    for v in vals:
        if v == 999:
            out.append(0x80)
            nfill += 1
        elif -99 <= v <= 127:
            out.append(v % 256)
        elif 128 <= v <= 998:
            nover += 1
            out.append(0)
        else:
            fail("%s code %d outside policy" % (path, v))
    return bytes(out), nfill, nover, raw


def main():
    data_root, manifest_path, plan_path = sys.argv[1:4]
    man = tomllib.load(open(manifest_path, "rb"))
    if man["dataset_id"] != DATASET_ID:
        fail("manifest dataset_id")
    series = [s for s in man["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or series[0]["role"] != "primary":
        fail("manifest series")
    ser = series[0]
    plan = []
    with open(plan_path) as f:
        f.readline()
        for line in f:
            if line.strip():
                seq, lidx, year, name, size, sha = line.rstrip("\n").split("\t")
                plan.append((int(seq), int(lidx), year, name, sha))
    if len(plan) != 1053 or [p[1] for p in plan] != list(range(0, 5265, 5)):
        fail("plan is not the pinned every-5th selection of 5,265 listing entries")
    dl = os.path.join(data_root, "downloads", DATASET_ID)
    expected = []
    dropped = []
    dropped_int8 = []
    years = set()
    for seq, lidx, year, name, sha in plan:
        date = name[13:21]
        payload, nfill, nover, raw = decode(os.path.join(dl, year, name), date)
        if sha != "-" and hashlib.sha256(raw).hexdigest() != sha:
            fail("%s sha256 differs from plan" % name)
        if nover:
            dropped_int8.append(date)
            continue
        if nfill / N >= 0.80:
            dropped.append(date)
            continue
        expected.append((date, payload, nfill))
        years.add(year)
    idx_path = os.path.join(data_root, "index", DATASET_ID, "samples.jsonl")
    rows = [json.loads(l) for l in open(idx_path) if l.strip()]
    if len(rows) != len(expected):
        fail("index has %d rows, expected %d" % (len(rows), len(expected)))
    sdir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(fn for fn in os.listdir(sdir))
    if on_disk != sorted(d + ".bin" for d, _, _ in expected):
        fail("sample directory contents differ from expected kept days")
    total = 0
    gmin, gmax = 127, -99
    hist = [0] * 256
    for row, (date, payload, nfill) in zip(rows, expected):
        rel = "samples/%s/%s/%s.bin" % (DATASET_ID, SERIES_ID, date)
        want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
                "numeric_kind": "int", "bit_width": 8, "endianness": "little",
                "element_size_bytes": 1, "sample_size_bytes": N, "value_count": N}
        for k, v in want.items():
            if row.get(k) != v:
                fail("index row %s field %s=%r, expected %r" % (date, k, row.get(k), v))
        got = open(os.path.join(data_root, rel), "rb").read()
        if got != payload:
            fail("sample %s differs from independent decode" % date)
        if row.get("fill_count") != nfill or row.get("sample_sha256") != hashlib.sha256(got).hexdigest():
            fail("index row %s fill/sha mismatch" % date)
        signed = [b - 256 if b > 127 else b for b in got if b != 0x80]
        distinct = len(set(signed))
        if distinct < 20:
            fail("sample %s degenerate (%d distinct valid codes)" % (date, distinct))
        if row.get("valid_min") != min(signed) or row.get("valid_max") != max(signed):
            fail("index row %s min/max mismatch" % date)
        gmin, gmax = min(gmin, min(signed)), max(gmax, max(signed))
        for b in got:
            hist[b] += 1
        total += len(got)
    if years != set(str(y) for y in range(1978, 1994)):
        fail("not every year 1978..1993 represented: %s" % sorted(years))
    if ser["sample_count"] != len(rows) or ser["total_size_bytes"] != total:
        fail("manifest sample_count/total_size_bytes %s/%s != realized %d/%d" % (
            ser["sample_count"], ser["total_size_bytes"], len(rows), total))
    top = max(range(256), key=lambda i: hist[i])
    if hist[top] / total >= 0.5:
        fail("one code covers %.3f of all values" % (hist[top] / total))
    if len(dropped_int8) > 30:
        fail("too many days dropped for codes > 127: %d" % len(dropped_int8))
    print("verified samples=%d dropped_code>127=%d (%s) dropped_fill>=0.80=%d (%s) bytes=%d valid_range=%d..%d fill_overall=%.4f years=%d" % (
        len(rows), len(dropped_int8), ",".join(dropped_int8), len(dropped), ",".join(dropped[:20]), total, gmin, gmax, hist[0x80] / total, len(years)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
