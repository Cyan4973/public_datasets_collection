#!/usr/bin/env python3
"""Verify: independently re-derive every GRADIENTS sample and check index/manifest.

Deliberately does not import ciao_fits.py or the build module: it re-inflates each
member with the stdlib gzip module (CRC32/ISIZE checked by gzip), walks the HDUs
with its own card scanner, re-applies the same record policy as build, decodes
values with struct '>f' and re-packs them as '<f', then byte-compares each
sample file. It also checks the index fields, the manifest sample_count and
total_size_bytes, rejects constant or zero-dominated samples and duplicate
samples. Usage: verify_gradients.py RECIPE_DIR DATA_ROOT
"""
from __future__ import annotations

import csv
import gzip
import hashlib
import json
import math
import os
import re
import struct
import sys
import tomllib

DATASET_ID = "hf_eso_vlt_ciao_ao_wfs_gradients_f32"
SERIES_ID = "ciao_wfs_gradients_f32"
NVAL = 68 * 2 * 15000


def cards_of(buf: bytes, pos: int) -> tuple[dict, int]:
    cards = {}
    while True:
        blk = buf[pos : pos + 2880]
        if len(blk) != 2880:
            raise SystemExit("truncated FITS header")
        pos += 2880
        for i in range(36):
            c = blk[80 * i : 80 * i + 80].decode("ascii", "replace")
            if c.startswith("END") and c[3:].strip() == "":
                return cards, pos
            if c[8:10] == "= ":
                k = c[:8].strip()
                v = c[10:]
                if v.lstrip().startswith("'"):
                    v = re.match(r"\s*'((?:[^']|'')*)'", v).group(1).replace("''", "'").rstrip()
                else:
                    v = v.split("/")[0].strip()
                cards.setdefault(k, v)


def hdus_of(buf: bytes) -> list[tuple[dict, int, int]]:
    out, pos = [], 0
    while pos < len(buf):
        cards, data = cards_of(buf, pos)
        naxis = int(cards["NAXIS"])
        n = 0
        if naxis:
            n = 1
            for i in range(1, naxis + 1):
                n *= int(cards[f"NAXIS{i}"])
        size = abs(int(cards["BITPIX"])) // 8 * int(cards.get("GCOUNT", 1)) * (int(cards.get("PCOUNT", 0)) + n)
        out.append((cards, data, size))
        pos = data + -(-size // 2880) * 2880
    if pos != len(buf):
        raise SystemExit("FITS HDU walk did not end at file end")
    return out


def loops(buf: bytes, cards: dict, data: int) -> dict:
    """Return {UID: (STATUS, FRAMERATE)} from AOT_LOOPS using TFORM widths."""
    widths, names, forms = [], [], []
    for i in range(1, int(cards["TFIELDS"]) + 1):
        f = cards[f"TFORM{i}"]
        m = re.match(r"(\d*)([A-Z])", f)
        r, code = int(m.group(1) or 1), m.group(2)
        widths.append(r * {"A": 1, "D": 8, "E": 4, "J": 4, "K": 8, "I": 2, "B": 1, "L": 1}[code])
        names.append(cards[f"TTYPE{i}"])
        forms.append(code)
    rowlen = int(cards["NAXIS1"])
    assert sum(widths) == rowlen
    res = {}
    for r in range(int(cards["NAXIS2"])):
        row, off = {}, data + r * rowlen
        for nm, w, code in zip(names, widths, forms):
            raw = buf[off : off + w]
            off += w
            if code == "A":
                row[nm] = raw.split(b"\0")[0].decode().strip()
            elif code == "D":
                row[nm] = struct.unpack(">d", raw)[0]
        res[row["UID"]] = (row.get("STATUS"), row.get("FRAMERATE"))
    return res


def expected(path: str) -> tuple[bytes | None, str | None]:
    with gzip.open(path, "rb") as fh:
        buf = fh.read()
    h = hdus_of(buf)
    byname = {}
    for cards, data, size in h[1:]:
        byname.setdefault(cards.get("EXTNAME"), []).append((cards, data, size))
    if len(byname.get("AOT_LOOPS", [])) != 1 or len(byname.get("GRADIENTS", [])) != 1:
        return None, "missing AOT_LOOPS/GRADIENTS"
    lp = loops(buf, *byname["AOT_LOOPS"][0][:2])
    ho, tt = lp.get("HO Loop"), lp.get("TT Loop")
    if not ho or not tt or ho[0] != "Closed" or tt[0] != "Closed":
        return None, "loop not closed"
    if ho[1] is None or not abs(ho[1] - 500.0) <= 1.0:
        return None, "frame rate"
    cards, data, size = byname["GRADIENTS"][0]
    shape = [int(cards[f"NAXIS{i}"]) for i in range(1, int(cards["NAXIS"]) + 1)]
    if int(cards["BITPIX"]) != -32 or shape != [68, 2, 15000] or size != NVAL * 4:
        return None, "shape"
    if float(cards.get("BSCALE", 1)) != 1 or float(cards.get("BZERO", 0)) != 0:
        return None, "bscale"
    vals = struct.unpack(f">{NVAL}f", buf[data : data + NVAL * 4])
    if not all(math.isfinite(v) for v in vals):
        return None, "non-finite"
    if min(vals) == max(vals):
        return None, "constant"
    if vals.count(0.0) / NVAL > 0.5:
        return None, "zero fraction"
    return struct.pack(f"<{NVAL}f", *vals), None


def main() -> None:
    recipe, root = sys.argv[1], sys.argv[2]
    manifest = tomllib.load(open(os.path.join(recipe, "manifest.toml"), "rb"))
    series = {s["id"]: s for s in manifest["series"]}
    if set(series) != {SERIES_ID}:
        raise SystemExit(f"unexpected manifest series {sorted(series)}")
    dl = os.path.join(root, "downloads", DATASET_ID)
    members = list(csv.DictReader(open(os.path.join(recipe, "members.tsv")), delimiter="\t"))
    idx = [json.loads(l) for l in open(os.path.join(root, "index", DATASET_ID, "samples.jsonl"))]
    by_member = {r["source_member"]: r for r in idx}
    if len(by_member) != len(idx):
        raise SystemExit("duplicate source_member in index")
    kept, hashes = 0, set()
    for m in members:
        base = os.path.basename(m["name"])
        exp, reason = expected(os.path.join(dl, "records", base))
        row = by_member.get(m["name"])
        if exp is None:
            if row is not None:
                raise SystemExit(f"{base} should be excluded ({reason}) but is indexed")
            print(f"excluded_ok {base}: {reason}")
            continue
        if row is None:
            raise SystemExit(f"{base} passes the policy but is missing from the index")
        want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "float",
                "bit_width": 32, "endianness": "little", "element_size_bytes": 4,
                "sample_size_bytes": NVAL * 4, "value_count": NVAL, "role": "primary",
                "night": m["night"], "telescope": m["telescope"]}
        for k, v in want.items():
            if row.get(k) != v:
                raise SystemExit(f"{base}: index {k}={row.get(k)!r} != {v!r}")
        sp = os.path.join(root, row["sample_path"])
        if not row["sample_path"].startswith(f"samples/{DATASET_ID}/{SERIES_ID}/"):
            raise SystemExit(f"bad sample_path {row['sample_path']}")
        got = open(sp, "rb").read()
        if got != exp:
            raise SystemExit(f"{base}: sample bytes differ from independent decode")
        digest = hashlib.sha256(got).hexdigest()
        if digest != row["sample_sha256"] or digest in hashes:
            raise SystemExit(f"{base}: sha256 mismatch or duplicate sample")
        hashes.add(digest)
        vals = struct.unpack(f"<{NVAL}f", got)
        if row["min"] != min(vals) or row["max"] != max(vals):
            raise SystemExit(f"{base}: index min/max disagree with stored float32")
        if abs(row["zero_fraction"] - vals.count(0.0) / NVAL) > 1e-12:
            raise SystemExit(f"{base}: zero_fraction mismatch")
        kept += 1
        print(f"sample_ok {os.path.basename(sp)}")
    if kept != len(idx):
        raise SystemExit(f"index has {len(idx)} rows, verified {kept}")
    on_disk = sorted(f for f in os.listdir(os.path.join(root, "samples", DATASET_ID, SERIES_ID)))
    if on_disk != sorted(os.path.basename(r["sample_path"]) for r in idx):
        raise SystemExit("sample directory contents differ from the index")
    s = series[SERIES_ID]
    if s["sample_count"] != kept or s["total_size_bytes"] != kept * NVAL * 4:
        raise SystemExit(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
                         f"!= realized {kept}/{kept * NVAL * 4}")
    if kept * NVAL < 10000 or NVAL < 1000:
        raise SystemExit("below acceptance floor")
    print(f"verify_ok samples={kept} values={kept * NVAL} bytes={kept * NVAL * 4}")


if __name__ == "__main__":
    main()
