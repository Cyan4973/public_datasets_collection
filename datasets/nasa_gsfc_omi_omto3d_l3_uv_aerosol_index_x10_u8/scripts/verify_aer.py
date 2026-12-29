#!/usr/bin/env python3
"""Independent verifier for nasa_gsfc_omi_omto3d_l3_uv_aerosol_index_x10_u8.

Re-derives every sample from the downloaded ASCII grid with a separate decoder
(per-band 1,080-character field strip, digit-by-digit I3 decode, no int()/regex on fields),
applies the same missing-value policy (999 -> 255; 888 -> 0; every other code 1..254;
drop days whose 999 fraction is >= 80%), and checks samples byte-for-byte, the index,
manifest totals, year coverage and degeneracy.
Usage: verify_aer.py <data_root> <manifest.toml> <plan.tsv>
"""
import hashlib
import json
import os
import sys
import tomllib

DATASET_ID = "nasa_gsfc_omi_omto3d_l3_uv_aerosol_index_x10_u8"
SERIES_ID = "uv_aerosol_index_x10_u8"
ROWS, COLS = 180, 360
N = ROWS * COLS
STRIP = COLS * 3  # 1,080 characters per band
FILE_SIZE = 202743
PLAN_ROWS = 2568
LISTING_TOTAL = 7704
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
PREFIX = "OMI-Aura_L3-OMTO3daer_"


def fail(msg):
    print("VERIFY FAIL: " + msg, file=sys.stderr)
    sys.exit(1)


def i3(field):
    """Decode a right-justified unsigned 3-character field digit by digit."""
    if len(field) != 3 or field[2] not in "0123456789":
        raise ValueError(field)
    val, seen = 0, False
    for ch in field:
        if ch == " ":
            if seen:
                raise ValueError(field)
        elif "0" <= ch <= "9":
            seen = True
            val = val * 10 + (ord(ch) - 48)
        else:
            raise ValueError(field)
    return val


def decode(path, date):
    raw = open(path, "rb").read()
    if len(raw) != FILE_SIZE:
        fail("%s size %d" % (path, len(raw)))
    txt = raw.decode("ascii")
    parts = txt.split("\n", 3)
    hdr, rest = parts[:3], parts[3]
    h0 = hdr[0]
    for token in ("OMI TO3 ADJSTD 360 RES", " Asc ", "GEN:"):
        if token not in h0:
            fail("%s header lacks %r" % (path, token))
    y, m, d = int(date[:4]), int(date[4:6]), int(date[6:])
    if ("%s %2d, %04d" % (MONTHS[m - 1], d, y)) not in h0:
        fail("%s header date does not match %s" % (path, date))
    if "360 bins" not in hdr[1] or "179.5  W  to 179.5  E" not in hdr[1] or "1.00 degree" not in hdr[1]:
        fail("%s longitude header" % path)
    if "180 bins" not in hdr[2] or "89.5  S  to  89.5  N" not in hdr[2] or "1.00 degree" not in hdr[2]:
        fail("%s latitude header" % path)
    lines = rest.split("\n")
    if lines[-1] == "":
        lines = lines[:-1]
    if len(lines) != ROWS * 15:
        fail("%s data line count %d" % (path, len(lines)))
    out = bytearray()
    nfill = nbelow = 0
    for b in range(ROWS):
        chunk = lines[15 * b:15 * b + 15]
        last = chunk[14]
        label = last[31:].split("=")
        if len(label) != 2 or label[0].strip() != "lat" or float(label[1]) != -89.5 + b:
            fail("%s band %d label %r" % (path, b, last[31:]))
        if any(len(l) != 76 for l in chunk[:14]) or any(l[:1] != " " for l in chunk):
            fail("%s band %d geometry" % (path, b))
        strip = "".join(l[1:] for l in chunk[:14]) + last[1:31]
        if len(strip) != STRIP:
            fail("%s band %d strip length %d" % (path, b, len(strip)))
        for k in range(0, STRIP, 3):
            try:
                v = i3(strip[k:k + 3])
            except ValueError as e:
                fail("%s band %d bad field %r" % (path, b, str(e)))
            if v == 999:
                out.append(255)
                nfill += 1
            elif v == 888:
                out.append(0)
                nbelow += 1
            elif 1 <= v <= 254:
                out.append(v)
            else:
                fail("%s code %d outside policy" % (path, v))
    if len(out) != N:
        fail("%s value count %d" % (path, len(out)))
    return bytes(out), nfill, nbelow, raw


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
    if len(plan) != PLAN_ROWS or [p[1] for p in plan] != list(range(1, LISTING_TOTAL, 3)):
        fail("plan is not the pinned every-3rd (offset 1) selection of 7,704 listing entries")
    dl = os.path.join(data_root, "downloads", DATASET_ID)
    expected = []
    dropped = []
    years = set()
    prev = ""
    for seq, lidx, year, name, sha in plan:
        if not name.startswith(PREFIX) or name[len(PREFIX) + 4] != "m":
            fail("plan name %s" % name)
        date = name[len(PREFIX):len(PREFIX) + 4] + name[len(PREFIX) + 5:len(PREFIX) + 9]
        if date <= prev or date[:4] != year or not ("20041001" <= date <= "20251231"):
            fail("plan date order/range at %s" % name)
        prev = date
        payload, nfill, nbelow, raw = decode(os.path.join(dl, year, name), date)
        if sha != "-" and hashlib.sha256(raw).hexdigest() != sha:
            fail("%s sha256 differs from plan" % name)
        if nfill / N >= 0.80:
            dropped.append(date)
            continue
        expected.append((date, payload, nfill, nbelow))
        years.add(year)
    idx_path = os.path.join(data_root, "index", DATASET_ID, "samples.jsonl")
    rows = [json.loads(l) for l in open(idx_path) if l.strip()]
    if len(rows) != len(expected):
        fail("index has %d rows, expected %d" % (len(rows), len(expected)))
    sdir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    if sorted(os.listdir(sdir)) != sorted(e[0] + ".bin" for e in expected):
        fail("sample directory contents differ from expected kept days")
    total = 0
    hist = [0] * 256
    for row, (date, payload, nfill, nbelow) in zip(rows, expected):
        rel = "samples/%s/%s/%s.bin" % (DATASET_ID, SERIES_ID, date)
        want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
                "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
                "element_size_bytes": 1, "sample_size_bytes": N, "value_count": N}
        for k, v in want.items():
            if row.get(k) != v:
                fail("index row %s field %s=%r, expected %r" % (date, k, row.get(k), v))
        got = open(os.path.join(data_root, rel), "rb").read()
        if got != payload:
            fail("sample %s differs from independent decode" % date)
        if (row.get("fill_count") != nfill or row.get("below_threshold_count") != nbelow
                or row.get("sample_sha256") != hashlib.sha256(got).hexdigest()):
            fail("index row %s fill/below/sha mismatch" % date)
        pos = [b for b in got if b != 255 and b != 0]
        if not pos:
            fail("sample %s has no AI >= 0.5 value (degenerate)" % date)
        if len(set(got)) < 5:
            fail("sample %s degenerate (%d distinct stored values)" % (date, len(set(got))))
        if (row.get("aerosol_count") != len(pos) or row.get("ai_x10_min") != min(pos)
                or row.get("ai_x10_max") != max(pos) or row.get("min") != min(got)
                or row.get("max") != max(got)):
            fail("index row %s aerosol count/min/max mismatch" % date)
        for b in got:
            hist[b] += 1
        total += len(got)
    if years != set(str(y) for y in range(2004, 2026)):
        fail("not every year 2004..2025 represented: %s" % sorted(years))
    if ser["sample_count"] != len(rows) or ser["total_size_bytes"] != total:
        fail("manifest sample_count/total_size_bytes %s/%s != realized %d/%d" % (
            ser["sample_count"], ser["total_size_bytes"], len(rows), total))
    top = max(range(256), key=lambda i: hist[i])
    if hist[top] / total >= 0.80:
        fail("one stored value (%d) covers %.3f of all values" % (top, hist[top] / total))
    pos_frac = sum(hist[1:255]) / total
    if pos_frac < 0.05:
        fail("AI >= 0.5 cells only %.4f of all values" % pos_frac)
    if len(set(i for i in range(1, 255) if hist[i])) < 50:
        fail("fewer than 50 distinct AI codes over the whole series")
    if len(dropped) > 100:
        fail("too many days dropped for 999 fraction >= 80%%: %d" % len(dropped))
    print("verified samples=%d dropped_fill999>=0.80=%d (%s) bytes=%d stored255=%.4f stored0=%.4f "
          "ai_pos=%.4f codes1_4=%d max_code=%d years=%d" % (
              len(rows), len(dropped), ",".join(dropped), total, hist[255] / total, hist[0] / total,
              pos_frac, sum(hist[1:5]), max(i for i in range(255) if hist[i]), len(years)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
