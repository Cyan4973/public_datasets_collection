#!/usr/bin/env python3
"""Author-time plan resolver for fao_wapor3_l1_monthly_npp_codes_i32.

Not used by download/build/verify. Reads the gismgr listing pages already
fetched by discover.sh, applies the pinned month rule, and for every selected
month walks the COG's IFD chain with small curl range GETs (header, each IFD,
IFD-6 tile arrays) plus one HEAD (size, md5, generation). Writes sources.tsv.

Usage: discover.py WORK_DIR PIN_DATE(YYYY-MM-DD) OUT_TSV
"""
from __future__ import annotations

import datetime as dt
import json
import struct
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import wapor_cog as w  # noqa: E402

UA = "openzl-public-datasets/1.0 (fao_wapor3_l1_monthly_npp_codes_i32 discover)"
MIN_AGE_DAYS = 60  # skip near-real-time months still inside FAO's revision window


def curl_range(url: str, a: int, b: int) -> bytes:
    for _ in range(5):
        p = subprocess.run(["curl", "-fsS", "-A", UA, "--max-time", "60", "-r", f"{a}-{b - 1}", url],
                           capture_output=True)
        if p.returncode == 0 and len(p.stdout) == b - a:
            return p.stdout
    raise w.CogError(f"range {a}-{b} failed for {url}")


def curl_head(url: str) -> dict:
    p = subprocess.run(["curl", "-fsSI", "-A", UA, "--max-time", "60", url], capture_output=True,
                       check=True, text=True)
    h = {}
    for ln in p.stdout.replace("\r", "").splitlines():
        if ":" in ln:
            k, v = ln.split(":", 1)
            k, v = k.strip().lower(), v.strip()
            if k == "x-goog-hash" and v.startswith("md5="):
                h["md5"] = v[4:]
            else:
                h[k] = v
    return h


def read_ifd(url: str, off: int) -> tuple[dict, int]:
    blk = curl_range(url, off, off + 8)
    n = struct.unpack("<Q", blk)[0]
    if not 0 < n < 100:
        raise w.CogError(f"bad IFD count {n} at {off}")
    blk = curl_range(url, off, off + 8 + 20 * n + 8)
    tags = {}
    for i in range(n):
        tag, typ, cnt = struct.unpack_from("<HHQ", blk, 8 + 20 * i)
        tags[tag] = (typ, cnt, blk[8 + 20 * i + 12: 8 + 20 * i + 20])
    return tags, struct.unpack_from("<Q", blk, 8 + 20 * n)[0]


def inline_int(tags: dict, tag: int) -> int:
    typ, cnt, raw = tags[tag]
    fmt = {3: "<H", 4: "<I", 16: "<Q"}[typ]
    return struct.unpack_from(fmt, raw)[0]


def resolve(item: dict) -> dict:
    url = item["downloadUrl"]
    h = curl_head(url)
    size = int(h["content-length"])
    if size != int(item["size"]["bytes"]):
        raise w.CogError(f"{item['code']}: HEAD size {size} != listing {item['size']['bytes']}")
    head = curl_range(url, 0, 16)
    if head[:4] != b"II+\x00":
        raise w.CogError("not BigTIFF")
    off = struct.unpack_from("<Q", head, 8)[0]
    chain = []
    while off:
        tags, nxt = read_ifd(url, off)
        chain.append((off, tags))
        off = nxt
    if len(chain) != w.N_IFDS:
        raise w.CogError(f"{item['code']}: {len(chain)} IFDs")
    ifd_off, t = chain[w.OV_IFD]
    if (inline_int(t, 256), inline_int(t, 257)) != (w.OV_W, w.OV_H):
        raise w.CogError("IFD6 dims")
    n = t[324][1]
    o_ptr = struct.unpack("<Q", t[324][2])[0]
    c_ptr = struct.unpack("<Q", t[325][2])[0]
    offs = list(struct.unpack("<%dQ" % n, curl_range(url, o_ptr, o_ptr + 8 * n)))
    cnts = list(struct.unpack("<%dQ" % n, curl_range(url, c_ptr, c_ptr + 8 * n)))
    return {
        "month": item["code"].rsplit(".", 1)[1], "raster_code": item["code"], "url": url,
        "file_size": size, "md5_b64": h["md5"], "generation": h.get("x-goog-generation", ""),
        "created": item["created"], "updated": item["updated"],
        "prefix_bytes": max(o + c + 4 for o, c in zip(offs, cnts)),
        "ov6_ifd_offset": ifd_off, "ov6_arrays_sha256": w.arrays_sha256(offs, cnts),
        "ov6_tile_bytes": sum(cnts),
    }


def main() -> int:
    work, pin, out = Path(sys.argv[1]), dt.date.fromisoformat(sys.argv[2]), sys.argv[3]
    items = []
    for p in sorted(work.glob("page_*.json")):
        items += json.loads(p.read_text())["response"]["items"]
    items = sorted({i["code"]: i for i in items}.values(), key=lambda i: i["code"])
    sel = []
    for it in items:
        created = dt.date.fromisoformat(it["created"][:10])
        if (pin - created).days >= MIN_AGE_DAYS:
            sel.append(it)
        else:
            print(f"skip {it['code']}: created {created}, {(pin - created).days} days before pin (< {MIN_AGE_DAYS})")
    print(f"listed={len(items)} selected={len(sel)} first={sel[0]['code']} last={sel[-1]['code']}")
    with ThreadPoolExecutor(8) as ex:
        rows = list(ex.map(resolve, sel))
    with open(out, "w") as f:
        f.write("\t".join(w.PLAN_COLS) + "\n")
        for r in rows:
            f.write("\t".join(str(r[c]) for c in w.PLAN_COLS) + "\n")
    print(f"wrote {out}: months={len(rows)} prefix_bytes_total={sum(r['prefix_bytes'] for r in rows)} "
          f"ov6_tile_bytes_total={sum(r['ov6_tile_bytes'] for r in rows)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
