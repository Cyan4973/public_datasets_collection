#!/usr/bin/env python3
"""Helper for the BCO-DMO 718403 LISST-Holo recipe (pure standard library).

Subcommands (used by download.sh and build.sh):
  check-page    --page FILE
  check-range   --headers FILE --file FILE --start N --end N --total N
  locate        --tail FILE
  check-cd      --cd FILE
  candidate     --cd FILE --slot S --attempt J
  check-member  --cd FILE --file FILE --index I
  build         --cd FILE --members DIR --samples DIR --index FILE --stats FILE --data-root DIR

Exit codes of check-member: 0 accepted frame, 3 valid but degenerate frame
(selection falls through to the next candidate), anything else = invalid.
"""
from __future__ import annotations

import argparse
import collections
import datetime
import hashlib
import json
import os
import re
import struct
import sys
import zlib

DATASET_ID = "bcodmo_magi_lisst_holo_inline_holograms_u8"
SERIES_ID = "lisst_holo_hologram_u8"

# Pins from the 2026-12-23 probe of RAW.zip (ETag "7350e8c640801cd8207a107c803c964d-1169",
# Last-Modified Thu, 17 Aug 2023 21:19:23 GMT).
ZIP_TOTAL = 12_256_385_706
CD_OFFSET = 12_255_454_910
CD_SIZE = 930_698
CD_ENTRIES = 9_142
CD_SHA256 = "3c4fd7df29462d5ae73a9f21eea3a000793b490bb6c51a0b3deec46c398772fc"
ZIP64_EOCD_OFFSET = 12_256_385_608

STRIDE = 40                      # every 40th member in central-directory order
WIDTH, HEIGHT = 1600, 1200
PGM_HEADER = b"P5\n1600 1200 255\n"
PIXELS = WIDTH * HEIGHT          # 1,920,000
TRAILER = 2048
MEMBER_SIZE = len(PGM_HEADER) + PIXELS + TRAILER   # 1,922,065
NAME_RE = re.compile(r"^004-\d{4}\.pgm$")
COPY_RE = re.compile(r"^(004-\d{4}) copy\.pgm$")
DROPPED_COPIES = ["004-2427 copy.pgm", "004-4225 copy.pgm"]
CANONICAL_FRAMES = CD_ENTRIES - len(DROPPED_COPIES)   # 9,140

# Degenerate-frame rule (fixed before building): a frame is rejected and the
# next member of the same 40-member window is tried if its pixel value range
# (max - min) is below 64 or its single most common value covers more than
# half of the pixels (laser-off / dark frames, e.g. 004-7393.pgm: max 14).
MIN_RANGE = 64
MAX_MODE_SHARE = 0.5

TRAILER_TS_MIN = int(datetime.datetime(2015, 5, 1, tzinfo=datetime.timezone.utc).timestamp())
TRAILER_TS_MAX = int(datetime.datetime(2016, 1, 1, tzinfo=datetime.timezone.utc).timestamp())


class Bad(Exception):
    pass


# ---------------------------------------------------------------- ZIP parsing
def parse_cd(data: bytes) -> list[dict]:
    out = []
    p = 0
    while p < len(data):
        if len(data) - p < 46:
            raise Bad(f"truncated central directory entry at {p}")
        (sig, _vm, _vn, flags, method, _mt, _md, crc, csize, usize, nlen, elen, clen,
         disk, _ia, _ea, loff) = struct.unpack("<IHHHHHHIIIHHHHHII", data[p:p + 46])
        if sig != 0x02014B50:
            raise Bad(f"bad central directory signature at {p}")
        name = data[p + 46:p + 46 + nlen].decode("ascii")
        extra = data[p + 46 + nlen:p + 46 + nlen + elen]
        q = 0
        while q + 4 <= len(extra):
            hid, hlen = struct.unpack("<HH", extra[q:q + 4])
            body = extra[q + 4:q + 4 + hlen]
            if hid == 0x0001:
                b = 0
                if usize == 0xFFFFFFFF:
                    usize = struct.unpack("<Q", body[b:b + 8])[0]; b += 8
                if csize == 0xFFFFFFFF:
                    csize = struct.unpack("<Q", body[b:b + 8])[0]; b += 8
                if loff == 0xFFFFFFFF:
                    loff = struct.unpack("<Q", body[b:b + 8])[0]; b += 8
                if disk == 0xFFFF:
                    disk = struct.unpack("<I", body[b:b + 4])[0]; b += 4
            q += 4 + hlen
        out.append({"name": name, "flags": flags, "method": method, "crc": crc,
                    "csize": csize, "usize": usize, "offset": loff, "disk": disk})
        p += 46 + nlen + elen + clen
    return out


def load_cd(path: str, pinned: bool = True) -> list[dict]:
    """Parse the central directory and return the canonical frame list.

    The byte span of each member runs to the next member's local header (the
    last one to the central directory). Two members named '004-NNNN copy.pgm'
    are byte-identical duplicates (same CRC-32 and sizes) of their originals;
    they are dropped before the stride is applied, so the canonical population
    is the 9,140 members named exactly 004-NNNN.pgm, in central-directory order.
    """
    data = open(path, "rb").read()
    if pinned:
        if len(data) != CD_SIZE:
            raise Bad(f"central directory size {len(data)} != {CD_SIZE}")
        sha = hashlib.sha256(data).hexdigest()
        if sha != CD_SHA256:
            raise Bad(f"central directory sha256 {sha} != pinned {CD_SHA256}")
    allents = parse_cd(data)
    if pinned and len(allents) != CD_ENTRIES:
        raise Bad(f"{len(allents)} entries, expected {CD_ENTRIES}")
    cd_offset = CD_OFFSET if pinned else None
    prev = -1
    for i, e in enumerate(allents):
        if e["offset"] <= prev:
            raise Bad(f"{e['name']}: local-header offsets not increasing")
        prev = e["offset"]
        nxt = allents[i + 1]["offset"] if i + 1 < len(allents) else cd_offset
        e["end"] = (nxt - 1) if nxt is not None else None   # inclusive end of the member's byte span
        if e["method"] != 8 or e["flags"] & 0x0009 or e["disk"] != 0:
            raise Bad(f"{e['name']}: method {e['method']} flags {e['flags']:#x} disk {e['disk']}")
        if e["usize"] != MEMBER_SIZE:
            raise Bad(f"{e['name']}: uncompressed size {e['usize']} != {MEMBER_SIZE}")
    by_name = {e["name"]: e for e in allents}
    ents, dropped = [], []
    for e in allents:
        if NAME_RE.match(e["name"]):
            ents.append(e)
            continue
        m = COPY_RE.match(e["name"])
        orig = by_name.get(m.group(1) + ".pgm") if m else None
        if orig is None or (orig["crc"], orig["csize"]) != (e["crc"], e["csize"]):
            raise Bad(f"unexpected member {e['name']!r} (not a duplicate of a canonical frame)")
        dropped.append(e["name"])
    if pinned and sorted(dropped) != sorted(DROPPED_COPIES):
        raise Bad(f"dropped duplicate members {dropped} != pinned {DROPPED_COPIES}")
    if pinned and len(ents) != CANONICAL_FRAMES:
        raise Bad(f"{len(ents)} canonical frames, expected {CANONICAL_FRAMES}")
    if len({e["name"] for e in ents}) != len(ents):
        raise Bad("duplicate canonical member names")
    return ents


def candidate_index(slot: int, attempt: int, n: int) -> int | None:
    if attempt < 0 or attempt >= STRIDE:
        return None
    i = slot * STRIDE + attempt
    return i if i < n else None


def n_slots(n: int) -> int:
    return (n + STRIDE - 1) // STRIDE


def parse_local(blob: bytes, ent: dict) -> bytes:
    """Return the compressed payload of a member span (local header + data)."""
    if len(blob) < 30:
        raise Bad("member span shorter than a local header")
    (sig, _ver, flags, method, _mt, _md, crc, csize, usize, nlen, elen) = struct.unpack("<IHHHHHIIIHH", blob[:30])
    if sig != 0x04034B50:
        raise Bad("bad local header signature")
    name = blob[30:30 + nlen].decode("ascii", "replace")
    if name != ent["name"]:
        raise Bad(f"local name {name!r} != central {ent['name']!r}")
    if method != 8 or flags & 0x0009:
        raise Bad(f"{name}: local method {method} flags {flags:#x}")
    if crc != ent["crc"]:
        raise Bad(f"{name}: local CRC {crc:#x} != central {ent['crc']:#x}")
    if csize not in (ent["csize"], 0xFFFFFFFF) or usize not in (ent["usize"], 0xFFFFFFFF):
        raise Bad(f"{name}: local sizes {csize}/{usize} differ from central")
    start = 30 + nlen + elen
    end = start + ent["csize"]
    if end > len(blob):
        raise Bad(f"{name}: span holds {len(blob) - start} payload bytes, need {ent['csize']}")
    return blob[start:end]


def inflate_member(blob: bytes, ent: dict) -> bytes:
    comp = parse_local(blob, ent)
    d = zlib.decompressobj(-15)
    raw = d.decompress(comp) + d.flush()
    if not d.eof:
        raise Bad(f"{ent['name']}: deflate stream not terminated")
    if len(raw) != ent["usize"]:
        raise Bad(f"{ent['name']}: inflated {len(raw)} bytes != {ent['usize']}")
    if zlib.crc32(raw) & 0xFFFFFFFF != ent["crc"]:
        raise Bad(f"{ent['name']}: CRC-32 mismatch after inflate")
    return raw


def split_pgm(raw: bytes, name: str) -> tuple[bytes, dict]:
    if raw[:len(PGM_HEADER)] != PGM_HEADER:
        raise Bad(f"{name}: PGM header {raw[:24]!r} != {PGM_HEADER!r}")
    px = raw[len(PGM_HEADER):len(PGM_HEADER) + PIXELS]
    tr = raw[len(PGM_HEADER) + PIXELS:]
    if len(px) != PIXELS or len(tr) != TRAILER:
        raise Bad(f"{name}: pixel/trailer lengths {len(px)}/{len(tr)}")
    ts = struct.unpack("<I", tr[:4])[0]
    if not (TRAILER_TS_MIN <= ts < TRAILER_TS_MAX):
        raise Bad(f"{name}: trailer timestamp {ts} outside 2015-05..2015-12 (trailer not instrument metadata?)")
    if tr[182:186] != b"1493":
        raise Bad(f"{name}: trailer serial field {tr[182:186]!r} != b'1493'")
    if tr.count(0) < 1400:
        raise Bad(f"{name}: trailer has only {tr.count(0)} zero bytes")
    info = {"trailer_unix_time": ts,
            "trailer_time_utc": datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    return px, info


def pixel_stats(px: bytes) -> dict:
    hist = [0] * 256
    for v, c in collections.Counter(px).items():
        hist[v] = c
    nz = [v for v in range(256) if hist[v]]
    mode_v = max(range(256), key=lambda v: hist[v])
    total = sum(v * c for v, c in enumerate(hist))
    return {"min": nz[0], "max": nz[-1], "distinct": len(nz), "mode_value": mode_v,
            "mode_share": round(hist[mode_v] / len(px), 6), "mean": round(total / len(px), 4)}


def is_degenerate(st: dict) -> bool:
    return (st["max"] - st["min"]) < MIN_RANGE or st["mode_share"] > MAX_MODE_SHARE


def examine(path: str, ent: dict) -> tuple[bytes, dict]:
    blob = open(path, "rb").read()
    if ent.get("end") is not None and len(blob) != ent["end"] - ent["offset"] + 1:
        raise Bad(f"{ent['name']}: span file {len(blob)} bytes != {ent['end'] - ent['offset'] + 1}")
    raw = inflate_member(blob, ent)
    px, info = split_pgm(raw, ent["name"])
    st = pixel_stats(px)
    st.update(info)
    return px, st


# ------------------------------------------------------------------ commands
def last_response(headers: str) -> tuple[int, dict]:
    # curl --dump-header with -L (and a CONNECT proxy) writes one block per
    # hop; the final block is the response whose body was saved.
    blocks = [b for b in re.split(r"\r?\n\r?\n", headers) if b.strip()]
    for block in reversed(blocks):
        lines = block.strip().splitlines()
        m = re.match(r"HTTP/\S+\s+(\d+)", lines[0])
        if m:
            hdr = {}
            for ln in lines[1:]:
                if ":" in ln:
                    k, v = ln.split(":", 1)
                    hdr[k.strip().lower()] = v.strip()
            return int(m.group(1)), hdr
    raise Bad("no HTTP response in headers")


def cmd_check_range(a) -> None:
    status, hdr = last_response(open(a.headers, encoding="latin-1").read())
    if status != 206:
        raise Bad(f"HTTP {status}, expected 206")
    want = f"bytes {a.start}-{a.end}/{a.total}"
    if hdr.get("content-range") != want:
        raise Bad(f"Content-Range {hdr.get('content-range')!r} != {want!r}")
    size = os.path.getsize(a.file)
    if size != a.end - a.start + 1:
        raise Bad(f"{a.file}: {size} bytes, expected {a.end - a.start + 1}")


def cmd_check_page(a) -> None:
    text = open(a.page, encoding="utf-8", errors="replace").read()
    need = ["**License:** Creative Commons Attribution 4.0 (https://creativecommons.org/licenses/by/4.0/)",
            "https://www.bco-dmo.org/dataset/718403",
            "file/8XB0xvMuYp2MM4/RAW.zip",
            "LISST-Holo"]
    for s in need:
        if s not in text:
            raise Bad(f"dataset page lacks {s!r}")
    print("dataset page OK: CC BY 4.0, RAW.zip listed")


def cmd_locate(a) -> None:
    t = open(a.tail, "rb").read()
    base = ZIP_TOTAL - len(t)
    i = t.rfind(b"PK\x05\x06")
    if i < 0:
        raise Bad("no EOCD in tail")
    _sig, _d, _dcd, n16, n16b, cds32, cdo32, _cl = struct.unpack("<IHHHHIIH", t[i:i + 22])
    j = t.rfind(b"PK\x06\x07", 0, i)
    if j < 0:
        raise Bad("no ZIP64 EOCD locator")
    _s, _disk, z64off, _nd = struct.unpack("<IIQI", t[j:j + 20])
    if z64off != ZIP64_EOCD_OFFSET or z64off < base:
        raise Bad(f"ZIP64 EOCD offset {z64off} != pinned {ZIP64_EOCD_OFFSET}")
    k = z64off - base
    (sig, _sz, _vm, _vn, _dn, _dcd, n_disk, n_all, cd_size, cd_off) = struct.unpack("<IQHHIIQQQQ", t[k:k + 56])
    if sig != 0x06064B50:
        raise Bad("bad ZIP64 EOCD signature")
    if (n_all, n_disk, cd_size, cd_off) != (CD_ENTRIES, CD_ENTRIES, CD_SIZE, CD_OFFSET):
        raise Bad(f"ZIP64 EOCD entries/size/offset {n_all}/{cd_size}/{cd_off} differ from pins")
    if cd_off + cd_size != z64off:
        raise Bad("central directory does not end at the ZIP64 EOCD")
    print(cd_off, cd_off + cd_size - 1)


def cmd_check_cd(a) -> None:
    ents = load_cd(a.cd)
    print(f"central directory OK: {len(ents)} members, {n_slots(len(ents))} slots of {STRIDE}")


def cmd_candidate(a) -> None:
    ents = load_cd(a.cd)
    i = candidate_index(a.slot, a.attempt, len(ents))
    if i is None:
        print("NONE")
        return
    e = ents[i]
    print(i, e["name"], e["offset"], e["end"])


def cmd_check_member(a) -> int:
    ents = load_cd(a.cd)
    e = ents[a.index]
    _px, st = examine(a.file, e)
    if is_degenerate(st):
        print(f"degenerate {e['name']}: {json.dumps(st)}")
        return 3
    print(f"ok {e['name']}: {json.dumps(st)}")
    return 0


def member_path(members: str, name: str) -> str:
    return os.path.join(members, name[:-4] + ".zipspan")


def cmd_build(a) -> None:
    ents = load_cd(a.cd)
    os.makedirs(a.samples, exist_ok=True)
    rows, stats_lines = [], []
    seen = {}
    skipped = []
    for slot in range(n_slots(len(ents))):
        chosen = None
        for attempt in range(STRIDE):
            i = candidate_index(slot, attempt, len(ents))
            if i is None:
                break
            e = ents[i]
            mp = member_path(a.members, e["name"])
            if not os.path.exists(mp):
                raise Bad(f"slot {slot}: candidate {e['name']} (attempt {attempt}) missing locally; rerun download.sh")
            px, st = examine(mp, e)
            if is_degenerate(st):
                stats_lines.append(f"{slot}\t{attempt}\t{e['name']}\trejected_degenerate\t{json.dumps(st, sort_keys=True)}")
                continue
            chosen = (i, attempt, e, px, st)
            break
        if chosen is None:
            skipped.append(slot)
            stats_lines.append(f"{slot}\t-\t-\tno_frame\t{{}}")
            continue
        i, attempt, e, px, st = chosen
        sha = hashlib.sha256(px).hexdigest()
        if sha in seen:
            raise Bad(f"{e['name']} duplicates {seen[sha]}")
        seen[sha] = e["name"]
        fname = f"slot{slot:03d}_{e['name'][:-4]}.bin"
        out = os.path.join(a.samples, fname)
        tmp = out + ".tmp"
        with open(tmp, "wb") as f:
            f.write(px)
        os.replace(tmp, out)
        stats_lines.append(f"{slot}\t{attempt}\t{e['name']}\temitted\t{json.dumps(st, sort_keys=True)}")
        rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": os.path.relpath(out, a.data_root),
            "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
            "element_size_bytes": 1, "sample_size_bytes": PIXELS, "value_count": PIXELS,
            "shape": [HEIGHT, WIDTH], "axes": ["image_row_y", "image_column_x"],
            "source_member": e["name"], "member_index": i, "slot": slot, "attempt": attempt,
            "member_crc32": f"{e['crc']:08x}", "sha256": sha,
            "min": st["min"], "max": st["max"], "mean": st["mean"], "distinct": st["distinct"],
            "mode_share": st["mode_share"], "trailer_time_utc": st["trailer_time_utc"],
        })
    keep = {os.path.basename(r["sample_path"]) for r in rows}
    for f in os.listdir(a.samples):
        if f not in keep:
            os.remove(os.path.join(a.samples, f))
    with open(a.index + ".tmp", "w") as f:
        for r in rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(a.index + ".tmp", a.index)
    with open(a.stats, "w") as f:
        f.write("slot\tattempt\tmember\tstatus\tstats\n" + "\n".join(stats_lines) + "\n")
    print(f"emitted {len(rows)} frames ({len(rows) * PIXELS} bytes); slots without frame: {skipped}; "
          f"degenerate candidates rejected: {sum(1 for s in stats_lines if 'rejected_degenerate' in s)}")


def main() -> int:
    ap = argparse.ArgumentParser()
    sp = ap.add_subparsers(dest="cmd", required=True)
    p = sp.add_parser("check-page"); p.add_argument("--page", required=True)
    p = sp.add_parser("check-range")
    for k in ("headers", "file"):
        p.add_argument(f"--{k}", required=True)
    for k in ("start", "end", "total"):
        p.add_argument(f"--{k}", type=int, required=True)
    p = sp.add_parser("locate"); p.add_argument("--tail", required=True)
    p = sp.add_parser("check-cd"); p.add_argument("--cd", required=True)
    p = sp.add_parser("candidate"); p.add_argument("--cd", required=True)
    p.add_argument("--slot", type=int, required=True); p.add_argument("--attempt", type=int, required=True)
    p = sp.add_parser("check-member"); p.add_argument("--cd", required=True)
    p.add_argument("--file", required=True); p.add_argument("--index", type=int, required=True)
    p = sp.add_parser("build")
    for k in ("cd", "members", "samples", "index", "stats", "data-root"):
        p.add_argument(f"--{k}", required=True)
    a = ap.parse_args()
    try:
        fn = {"check-page": cmd_check_page, "check-range": cmd_check_range, "locate": cmd_locate,
              "check-cd": cmd_check_cd, "candidate": cmd_candidate, "check-member": cmd_check_member,
              "build": cmd_build}[a.cmd]
        rc = fn(a)
        return rc or 0
    except Bad as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
