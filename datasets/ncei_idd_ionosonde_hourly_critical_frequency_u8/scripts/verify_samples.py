#!/usr/bin/env python3
"""Independent verifier for ncei_idd_ionosonde_hourly_critical_frequency_u8.

Re-decodes every use=yes IIWG file with its own cursor-based reader (it does
not import scripts/iwg.py), re-applies the same selection and missing-value
policy, and checks every sample file byte for byte, plus the index and the
manifest totals. Rejects constant or degenerate series.
"""
import argparse
import calendar
import hashlib
import json
import os
import sys
import tomllib
from collections import Counter

DATASET_ID = "ncei_idd_ionosonde_hourly_critical_frequency_u8"
WANT = {"00": ("fof2_0p1mhz_u8", "fof2"), "30": ("foes_0p1mhz_u8", "foes"),
        "32": ("fbes_0p1mhz_u8", "fbes"), "42": ("fmin_0p1mhz_u8", "fmin"),
        "51": ("fxi_0p1mhz_u8", "fxi")}
FLOOR = 1000
BLOCK_SHARE = 0.05   # >= this share of a month block's numeric fields > 255 (or misaligned) -> drop block
DISTINCT_MIN = 5
MODE_MAX = 0.90
# Known source files whose final monthly block is cut off (data end mid-line);
# that month alone is dropped. Must agree with the build's pinned list.
TRUNC_TAIL = {"35289.iwg": (1989, 6)}


class EndOfData(Exception):
    pass


def fail(msg):
    sys.exit("VERIFY FAIL: " + msg)


class Cursor:
    def __init__(self, raw, label):
        if b"\r\n" not in raw[:400]:
            fail(f"{label}: not CRLF")
        self.lines = raw.decode("latin-1").split("\r\n")
        if self.lines and self.lines[-1] == "":
            self.lines.pop()
        self.pos = 0
        self.label = label

    def done(self):
        return self.pos >= len(self.lines)

    def line(self):
        if self.pos >= len(self.lines):
            raise EndOfData()
        s = self.lines[self.pos]
        self.pos += 1
        if len(s) > 120:
            fail(f"{self.label}: line {self.pos} longer than 120 chars")
        return s

    def fields(self, count, width):
        per = 120 // width
        out = []
        while len(out) < count:
            s = self.line().ljust(120)
            out += [s[j * width:(j + 1) * width] for j in range(per)]
        return out[:count]


def read_months(raw, label):
    cur = Cursor(raw, label)
    hdr0 = cur.lines[0]
    code0 = hdr0[30:35].strip()
    scale0 = hdr0[49:59].strip()
    months = []
    while not cur.done():
        h = cur.line()
        if h != hdr0 and (h[30:35].strip() != code0 or h[49:59].strip() != scale0):
            fail(f"{label}: bad station header at line {cur.pos}")
        if cur.done():
            fail(f"{label}: station header at EOF")
        first = cur.lines[cur.pos].ljust(120)
        ym = (int(first[0:4]), int(first[4:8]))
        days = int(first[8:12])
        try:
            ints = [int(x) for x in cur.fields(5 + days, 4)]
            year, month, days, npar, total = ints[:5]
            per_day = ints[5:]
            if sum(per_day) != total:
                fail(f"{label}: day counts do not sum to total")
            names = [x.strip() for x in cur.fields(npar, 10)]
            units = [x.strip() for x in cur.fields(npar, 10)]
            codes = cur.fields(npar, 2)
            times = cur.fields(total, 6)
            params = []
            for p in range(npar):
                params.append((codes[p], names[p], units[p], cur.fields(total, 5)))
                for _ in range(6):
                    cur.line()
        except EndOfData:
            if TRUNC_TAIL.get(label) == ym:
                truncated = True
                break
            fail(f"{label}: unexpected end of file in block {ym}")
        months.append((year, month, days, per_day, times, params, hdr0))
    else:
        truncated = False
    if label in TRUNC_TAIL and not truncated:
        fail(f"{label}: expected truncated final block {TRUNC_TAIL[label]} not found")
    return months


def hourly(year, month, days, per_day, times):
    if days != calendar.monthrange(year, month)[1] or set(per_day) != {24}:
        return False
    return all(int(t[0:2]) == k % 24 and t[2:6] == "0000" for k, t in enumerate(times))


def day_of_year_hours(year, month):
    return sum(calendar.monthrange(year, m)[1] for m in range(1, month)) * 24


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sources", required=True)
    ap.add_argument("--downloads", required=True)
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--manifest", required=True)
    a = ap.parse_args()

    with open(a.sources, encoding="utf-8") as fh:
        cols = fh.readline().rstrip("\n").split("\t")
        rows = [dict(zip(cols, ln.rstrip("\n").split("\t"))) for ln in fh if ln.strip()]
    rows = sorted((r for r in rows if r["use"] == "yes"), key=lambda r: r["filename"])
    if not rows:
        fail("no use=yes sources")

    taken = {}
    over255 = 0
    blocks_dropped = 0
    blocks_shifted = 0
    degenerate = 0
    for r in rows:
        path = os.path.join(a.downloads, r["year"], r["filename"])
        raw = open(path, "rb").read()
        if len(raw) != int(r["size_bytes"]):
            fail(f"{path}: size mismatch")
        if r["sha256"] not in ("", "-") and hashlib.sha256(raw).hexdigest() != r["sha256"]:
            fail(f"{path}: sha256 mismatch")
        if raw[49:55].decode("latin-1").upper() != "MANUAL":
            fail(f"{path}: not MANUAL scaling")
        for (year, month, days, per_day, times, params, hdr) in read_months(raw, r["filename"]):
            key = (r["filename"][:3], year, month)
            if key in taken or not hourly(year, month, days, per_day, times):
                continue
            taken[key] = (params, r["filename"], hdr)

    expected = {}  # sample_path -> (bytes, role)
    for (prefix, year, month) in sorted(taken):
        params, fname, hdr = taken[(prefix, year, month)]
        base = day_of_year_hours(year, month)
        used = set()
        for code, name, unit, cells in params:
            if code not in WANT or code in used:
                continue
            sid, lname = WANT[code]
            if name.lower() != lname or unit != "0.1 MHz":
                continue
            used.add(code)
            nums = []
            shifted = 0
            for k, c in enumerate(cells):
                field = c[0:3]
                digits = field.strip()
                if not digits:
                    continue                      # blank value field: missing
                if not digits.isdecimal() or " " in digits:
                    shifted += 1                  # not an integer: bad layout
                    continue
                # I3 must be right-justified, and the qualifier column is never a digit
                if field[2] == " " or c[3].isdecimal():
                    shifted += 1
                    continue
                nums.append((k, int(digits)))
            if shifted and shifted / (shifted + len(nums)) >= BLOCK_SHARE:
                blocks_shifted += 1
                continue
            big = [v for _, v in nums if v > 255]
            if nums and len(big) / len(nums) >= BLOCK_SHARE:
                blocks_dropped += 1
                continue
            ent = expected.setdefault((sid, prefix, year), [bytearray(), []])
            for k, v in nums:
                if v > 255:
                    over255 += 1
                    continue
                ent[0].append(v)
                ent[1].append(base + k)

    want_files = {}
    max_share = {}
    for (sid, prefix, year), (vals, hours) in expected.items():
        if len(vals) < FLOOR:
            continue
        cnt = Counter(vals)
        if len(cnt) < DISTINCT_MIN or cnt.most_common(1)[0][1] / len(vals) > MODE_MAX:
            degenerate += 1
            continue
        stem = f"{prefix}_{year}"
        want_files[f"samples/{DATASET_ID}/{sid}/{stem}.u8"] = bytes(vals)
        aux = sid.replace("_0p1mhz_u8", "_hour_of_year_u16")
        want_files[f"samples/{DATASET_ID}/{aux}/{stem}.u16"] = b"".join(h.to_bytes(2, "little") for h in hours)
        if hours != sorted(set(hours)) or hours[-1] > 8783:
            fail(f"{sid} {stem}: hour index not strictly increasing within the year")
        share = cnt.most_common(1)[0][1] / len(vals)
        max_share[sid] = max(max_share.get(sid, 0.0), share)

    # index
    idx_path = os.path.join(a.data_dir, "index", DATASET_ID, "samples.jsonl")
    idx = [json.loads(ln) for ln in open(idx_path, encoding="utf-8")]
    seen = set()
    for row in idx:
        p = row["sample_path"]
        if p in seen:
            fail(f"duplicate index row {p}")
        seen.add(p)
        if p not in want_files:
            fail(f"index row not re-derived: {p}")
        data = open(os.path.join(a.data_dir, p), "rb").read()
        if data != want_files[p]:
            fail(f"sample bytes differ from re-derivation: {p}")
        if p.endswith(".u8"):
            # direct check on the emitted file: not constant / degenerate
            c8 = Counter(data)
            if len(data) < FLOOR or len(c8) < DISTINCT_MIN or c8.most_common(1)[0][1] / len(data) > MODE_MAX:
                fail(f"{p}: degenerate or below floor in emitted sample")
        w = 8 if p.endswith(".u8") else 16
        exp = dict(dataset_id=DATASET_ID, numeric_kind="uint", bit_width=w, endianness="little",
                   element_size_bytes=w // 8, sample_size_bytes=len(data), value_count=len(data) // (w // 8),
                   role="primary" if w == 8 else "auxiliary")
        for k, v in exp.items():
            if row.get(k) != v:
                fail(f"{p}: index field {k}={row.get(k)!r}, expected {v!r}")
        if row["series_id"] != p.split("/")[2]:
            fail(f"{p}: series_id mismatch")
    missing = set(want_files) - seen
    if missing:
        fail(f"{len(missing)} re-derived samples missing from index, e.g. {sorted(missing)[0]}")
    on_disk = set()
    root = os.path.join(a.data_dir, "samples", DATASET_ID)
    for d, _, files in os.walk(root):
        for f in files:
            on_disk.add(os.path.relpath(os.path.join(d, f), a.data_dir))
    if on_disk != seen:
        fail(f"sample tree has {len(on_disk - seen)} unindexed files")

    # manifest totals
    man = tomllib.load(open(a.manifest, "rb"))
    by_series = {}
    for p, data in want_files.items():
        s = by_series.setdefault(p.split("/")[2], [0, 0])
        s[0] += 1
        s[1] += len(data)
    mser = {s["id"]: s for s in man["series"]}
    if set(mser) != set(by_series):
        fail(f"manifest series {sorted(mser)} != realized {sorted(by_series)}")
    for sid, (n, b) in sorted(by_series.items()):
        if mser[sid]["sample_count"] != n or mser[sid]["total_size_bytes"] != b:
            fail(f"manifest {sid}: sample_count/total_size_bytes {mser[sid]['sample_count']}/"
                 f"{mser[sid]['total_size_bytes']} != realized {n}/{b}")
        extra = f" max_mode_share={max_share[sid]:.3f}" if sid in max_share else ""
        print(f"ok {sid}: samples={n} bytes={b}{extra}")
    prim = [len(d) for p, d in want_files.items() if p.endswith(".u8")]
    prim.sort()
    med = (prim[(len(prim) - 1) // 2] + prim[len(prim) // 2]) / 2
    print(f"primary samples={len(prim)} values={sum(prim)} median={med} dropped_over_255={over255} "
          f"dropped_blocks_not_0p1mhz={blocks_dropped} dropped_blocks_bad_layout={blocks_shifted} dropped_degenerate_samples={degenerate}")
    if sum(prim) < 10000 or med < FLOOR:
        fail("acceptance floor not met")
    print("VERIFY OK")


if __name__ == "__main__":
    main()
