#!/usr/bin/env python3
"""MTBLS13213 helper: ZIP central-directory resolution, ranged-member
validation and Bruker parameter checks (pure standard library).

EBI's FTP-over-HTTPS front end (through the proxy) frequently refuses new
connections (HTTP 503 at CONNECT), but serves many ranges quickly over one
kept-alive connection. Network I/O is therefore done by curl reading batched
config files (-K, one `next` segment per range) that this helper writes; the
helper then validates whatever arrived and lists what must be re-fetched.

Subcommands
  selftest  --workdir DIR
      Build a synthetic ZIP with data-descriptor members (fake 1r/procs/acqus)
      and check that resolve/member decoding round-trips byte-exactly.
  cfg       --stage tail|params|ranges --dir DIR --ids FILE --base URL
            --out-prefix PATH [--members TSV] [--chunks N]
      Write curl config files PATH.<k>.cfg for every id whose stage output is
      not yet validated.
  resolve-all --dir DIR --ids FILE      (discovery, stage tail)
      Parse EOCD + central directory from <id>.tail (suffix range) into
      <id>.plan.json with byte ranges / CRCs of 1r, procs and acqus.
  params-all  --dir DIR --ids FILE      (discovery, stage params)
      Inflate <id>.procs / <id>.acqus and write <id>.verdict.json.
  member-all  --dir DIR --members TSV   (download, stage ranges)
      Validate <id>.a / <id>.b (HTTP 206, exact Content-Range, pinned ETag,
      local headers, DEFLATE termination, data descriptor, CRC32, sizes,
      selection rule, non-degenerate 1r) and write <id>.ok.json; invalid
      partial files are deleted so the next round re-fetches them.
All batch subcommands print 'pending=<n>' as their last line.

Range A = [local offset of <id>/pdata/1/1r, last byte of <id>/pdata/1/procs]
(1r, auditp.txt, intrng, outd, proc, procs are contiguous in every archive);
range B = the acqus member [local offset, last byte before the next member].
"""
from __future__ import annotations

import argparse
import json
import os
import re
import struct
import sys
import zlib

SI_EXPECTED = 65536
R1_BYTES = SI_EXPECTED * 4
PULPROG = "noesygppr1d"
SOLVENT = "urine"
SFO1_MIN, SFO1_MAX = 700.0, 700.3

MEMBERS_COLUMNS = [
    "id", "zip_bytes", "etag", "range_a_start", "range_a_end",
    "r1_csz", "r1_crc", "procs_off", "procs_csz", "procs_usz", "procs_crc",
    "acqus_off", "acqus_end", "acqus_csz", "acqus_usz", "acqus_crc",
]


class Bad(Exception):
    pass


# --------------------------------------------------------------------------- ZIP

def parse_central_directory(tail: bytes, tail_start: int, zip_bytes: int) -> list[dict]:
    """Entries sorted by local offset, each with 'end' = last byte of the member
    (next member's local offset - 1, or central-directory offset - 1)."""
    e = tail.rfind(b"PK\x05\x06")
    if e < 0 or len(tail) - e < 22:
        raise Bad("no EOCD in tail")
    sig, disk, cddisk, n_disk, n, cd_size, cd_off, clen = struct.unpack("<IHHHHIIH", tail[e:e + 22])
    if disk or cddisk or n_disk != n:
        raise Bad("multi-disk ZIP")
    if e + 22 + clen != len(tail):
        raise Bad("EOCD comment length does not reach end of file")
    if cd_off == 0xFFFFFFFF or n == 0xFFFF:
        raise Bad("ZIP64 not expected")
    if tail_start + e != cd_off + cd_size:
        raise Bad(f"central directory does not end at EOCD ({tail_start + e} != {cd_off}+{cd_size})")
    p = cd_off - tail_start
    if p < 0:
        raise Bad("tail too short for central directory")
    entries = []
    for _ in range(n):
        if tail[p:p + 4] != b"PK\x01\x02":
            raise Bad("bad central directory signature")
        (_sig, _vm, _vn, flags, method, _t, _d, crc, csz, usz, nl, xl, cl,
         _ds, _ia, _ea, off) = struct.unpack("<IHHHHHHIIIHHHHHII", tail[p:p + 46])
        name = tail[p + 46:p + 46 + nl].decode("utf-8")
        entries.append({"name": name, "flags": flags, "method": method, "crc": crc,
                        "csz": csz, "usz": usz, "off": off})
        p += 46 + nl + xl + cl
    if p != e:
        raise Bad("central directory size mismatch")
    entries.sort(key=lambda x: x["off"])
    for a, b in zip(entries, entries[1:] + [None]):
        a["end"] = (b["off"] if b else cd_off) - 1
        if a["end"] < a["off"] + 30 + a["csz"]:
            raise Bad(f"member {a['name']} overlaps the next one")
    if entries and entries[0]["off"] != 0:
        raise Bad("first member not at offset 0")
    if len({x["off"] for x in entries}) != len(entries):
        raise Bad("duplicate member offsets")
    return entries


def decode_member(buf: bytes, rel: int, name: str, csz: int, usz: int, crc: int, end_rel: int) -> bytes:
    """Decode one ZIP member whose local header starts at buf[rel] and whose
    record (incl. data descriptor) ends at buf[end_rel] (inclusive)."""
    if buf[rel:rel + 4] != b"PK\x03\x04":
        raise Bad(f"{name}: bad local header signature")
    (_sig, _ver, flags, method, _t, _d, lcrc, lcsz, lusz, nl, xl) = struct.unpack("<IHHHHHIIIHH", buf[rel:rel + 30])
    lname = buf[rel + 30:rel + 30 + nl].decode("utf-8")
    if lname != name:
        raise Bad(f"local name {lname!r} != {name!r}")
    if method != 8:
        raise Bad(f"{name}: method {method} != 8")
    if not flags & 8 and (lcrc, lcsz, lusz) != (crc, csz, usz):
        raise Bad(f"{name}: local header sizes/CRC disagree with central directory")
    ds = rel + 30 + nl + xl
    data = buf[ds:ds + csz]
    if len(data) != csz:
        raise Bad(f"{name}: truncated member data")
    d = zlib.decompressobj(-15)
    out = d.decompress(data) + d.flush()
    if not d.eof or d.unused_data:
        raise Bad(f"{name}: DEFLATE stream does not end exactly at compressed size")
    if len(out) != usz or zlib.crc32(out) != crc:
        raise Bad(f"{name}: size/CRC32 mismatch after inflate")
    tail = buf[ds + csz:end_rel + 1]
    if flags & 8:
        if tail[:4] == b"PK\x07\x08":
            tail = tail[4:]
        if len(tail) < 12 or struct.unpack("<III", tail[:12]) != (crc, csz, usz):
            raise Bad(f"{name}: data descriptor mismatch")
        if len(tail) != 12:
            raise Bad(f"{name}: unexpected bytes after data descriptor")
    elif tail:
        raise Bad(f"{name}: unexpected bytes after member data")
    return out


def resolve(tail: bytes, tail_start: int, zip_bytes: int, sid: str) -> dict:
    entries = parse_central_directory(tail, tail_start, zip_bytes)
    by = {x["name"]: x for x in entries}
    want = {k: f"{sid}/{v}" for k, v in (("r1", "pdata/1/1r"), ("procs", "pdata/1/procs"), ("acqus", "acqus"))}
    for k, nm in want.items():
        if nm not in by:
            raise Bad(f"missing member {nm}")
        if by[nm]["method"] != 8:
            raise Bad(f"{nm}: method {by[nm]['method']}")
    r1, pr, aq = (by[want[k]] for k in ("r1", "procs", "acqus"))
    if r1["usz"] != R1_BYTES:
        raise Bad(f"1r uncompressed size {r1['usz']} != {R1_BYTES}")
    if not r1["off"] < pr["off"]:
        raise Bad("procs does not follow 1r")
    if pr["end"] - r1["off"] + 1 > 400_000:
        raise Bad("range A unexpectedly large")
    return {"id": sid, "zip_bytes": zip_bytes, "range_a_start": r1["off"], "range_a_end": pr["end"],
            "r1_csz": r1["csz"], "r1_crc": f"{r1['crc']:08x}",
            "procs_off": pr["off"], "procs_end": pr["end"], "procs_csz": pr["csz"], "procs_usz": pr["usz"],
            "procs_crc": f"{pr['crc']:08x}",
            "acqus_off": aq["off"], "acqus_end": aq["end"], "acqus_csz": aq["csz"], "acqus_usz": aq["usz"],
            "acqus_crc": f"{aq['crc']:08x}"}


# --------------------------------------------------------------- HTTP headers

def parse_headers(path: str) -> dict:
    """Last HTTP response block of a curl -D dump (proxy CONNECT blocks skipped)."""
    text = open(path, "rb").read().decode("latin-1")
    blocks = [b for b in re.split(r"\r?\n\r?\n", text) if b.strip()]
    last = blocks[-1].splitlines()
    status = last[0].split()
    hdr = {"_status": int(status[1])}
    for line in last[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            hdr[k.strip().lower()] = v.strip()
    return hdr


def check_range_headers(path: str, start: int, end: int, zip_bytes: int, etag: str | None) -> dict:
    h = parse_headers(path)
    if h["_status"] != 206:
        raise Bad(f"HTTP status {h['_status']} != 206")
    want = f"bytes {start}-{end}/{zip_bytes}"
    if h.get("content-range") != want:
        raise Bad(f"Content-Range {h.get('content-range')!r} != {want!r}")
    if etag is not None and h.get("etag") != etag:
        raise Bad(f"ETag {h.get('etag')!r} != pinned {etag!r}")
    return h


# ------------------------------------------------------------ Bruker params

def jcamp(text: str) -> dict:
    out = {}
    for line in text.splitlines():
        m = re.match(r"##\$?([A-Za-z0-9_]+)=\s*(.*)$", line)
        if m:
            out[m.group(1)] = m.group(2).strip()
    return out


def param_verdict(procs: dict, acqus: dict) -> dict:
    """Selection rule; returns {'ok': bool, 'reasons': [...], 'nc_proc': int, ...}."""
    reasons = []
    try:
        si, dtypp, bytordp, nc = (int(procs[k]) for k in ("SI", "DTYPP", "BYTORDP", "NC_proc"))
    except (KeyError, ValueError) as exc:
        return {"ok": False, "reasons": [f"procs parse: {exc}"]}
    if si != SI_EXPECTED:
        reasons.append(f"SI={si}")
    if dtypp != 0:
        reasons.append(f"DTYPP={dtypp}")
    if bytordp != 0:
        reasons.append(f"BYTORDP={bytordp}")
    pulprog = acqus.get("PULPROG", "")
    solvent = acqus.get("SOLVENT", "")
    try:
        sfo1 = float(acqus.get("SFO1", "nan"))
    except ValueError:
        sfo1 = float("nan")
    if pulprog != f"<{PULPROG}>":
        reasons.append(f"PULPROG={pulprog}")
    if not SFO1_MIN <= sfo1 <= SFO1_MAX:
        reasons.append(f"SFO1={sfo1}")
    if solvent != f"<{SOLVENT}>":
        reasons.append(f"SOLVENT={solvent}")
    return {"ok": not reasons, "reasons": reasons, "nc_proc": nc, "sfo1": sfo1,
            "pulprog": pulprog, "solvent": solvent, "si": si}


def r1_stats(raw: bytes) -> dict:
    if len(raw) != R1_BYTES:
        raise Bad(f"1r is {len(raw)} bytes")
    vals = struct.unpack(f"<{SI_EXPECTED}i", raw)
    distinct = len(set(vals))
    lo, hi = min(vals), max(vals)
    if distinct < 1000 or lo == hi or max(abs(lo), abs(hi)) < (1 << 20):
        raise Bad(f"degenerate 1r (distinct={distinct}, min={lo}, max={hi})")
    return {"min": lo, "max": hi, "distinct": distinct}


# ---------------------------------------------------------------- members.tsv

def read_members(path: str) -> dict:
    rows = {}
    with open(path, encoding="utf-8") as fh:
        head = fh.readline().rstrip("\n").split("\t")
        if head != MEMBERS_COLUMNS:
            raise Bad(f"members.tsv header {head}")
        for line in fh:
            r = dict(zip(head, line.rstrip("\n").split("\t")))
            for k in head:
                if k not in ("id", "etag") and not k.endswith("_crc"):
                    r[k] = int(r[k])
            rows[r["id"]] = r
    return rows


def decode_sample(range_a: bytes, range_b: bytes, row: dict) -> tuple[bytes, dict, dict]:
    """Return (1r bytes, procs params, acqus params) from the two fetched ranges."""
    a0 = row["range_a_start"]
    if len(range_a) != row["range_a_end"] - a0 + 1:
        raise Bad("range A length")
    if len(range_b) != row["acqus_end"] - row["acqus_off"] + 1:
        raise Bad("range B length")
    sid = row["id"]
    # 1r: its record ends where the next member begins; walk to find it
    # (the next member's local header follows the data descriptor).
    r1_end = _record_end(range_a, 0, f"{sid}/pdata/1/1r", row["r1_csz"])
    r1 = decode_member(range_a, 0, f"{sid}/pdata/1/1r", row["r1_csz"], R1_BYTES, int(row["r1_crc"], 16), r1_end)
    prel = row["procs_off"] - a0
    procs = decode_member(range_a, prel, f"{sid}/pdata/1/procs", row["procs_csz"], row["procs_usz"],
                          int(row["procs_crc"], 16), len(range_a) - 1)
    acqus = decode_member(range_b, 0, f"{sid}/acqus", row["acqus_csz"], row["acqus_usz"],
                          int(row["acqus_crc"], 16), len(range_b) - 1)
    return r1, jcamp(procs.decode("latin-1")), jcamp(acqus.decode("latin-1"))


def _record_end(buf: bytes, rel: int, name: str, csz: int) -> int:
    nl, xl = struct.unpack("<HH", buf[rel + 26:rel + 30])
    flags = struct.unpack("<H", buf[rel + 6:rel + 8])[0]
    p = rel + 30 + nl + xl + csz
    if flags & 8:
        p += 16 if buf[p:p + 4] == b"PK\x07\x08" else 12
    if buf[p:p + 4] != b"PK\x03\x04":
        raise Bad(f"{name}: next local header not found after record")
    return p - 1


# ------------------------------------------------------------------ selftest

def _synthetic_zip(sid: str) -> tuple[bytes, dict]:
    import random
    rnd = random.Random(7)
    vals = [int(rnd.gauss(0, 2e4)) for _ in range(SI_EXPECTED)]
    for c in (1000, 30000, 52000):
        for k in range(-40, 41):
            vals[c + k] += int(3e8 / (1 + (k / 4) ** 2))
    r1 = struct.pack(f"<{SI_EXPECTED}i", *vals)
    procs = b"##TITLE= Parameter file\n##$BYTORDP= 0\n##$DTYPP= 0\n##$NC_proc= 12\n##$SI= 65536\n##END=\n"
    acqus = b"##$PULPROG= <noesygppr1d>\n##$SFO1= 700.1333\n##$SOLVENT= <urine>\n##END=\n"
    members = [("EA", b"x" * 400), ("acqus", acqus), ("fid", os.urandom(5000)), ("pdata/1/1i", os.urandom(3000)),
               ("pdata/1/1r", r1), ("pdata/1/auditp.txt", b"audit" * 50), ("pdata/1/procs", procs),
               ("pdata/1/title", b"\n")]
    out = bytearray()
    cd = bytearray()
    for i, (nm, data) in enumerate(members):
        name = f"{sid}/{nm}".encode()
        c = zlib.compressobj(6, zlib.DEFLATED, -15)
        comp = c.compress(data) + c.flush()
        crc = zlib.crc32(data)
        off = len(out)
        out += struct.pack("<IHHHHHIIIHH", 0x04034B50, 20, 8, 8, 0, 0, 0, 0, 0, len(name), 0) + name + comp
        # Alternate signed / unsigned data descriptors to exercise both forms.
        out += (b"PK\x07\x08" if i % 2 == 0 else b"") + struct.pack("<III", crc, len(comp), len(data))
        cd += struct.pack("<IHHHHHHIIIHHHHHII", 0x02014B50, 20, 20, 8, 8, 0, 0, crc, len(comp), len(data),
                          len(name), 0, 0, 0, 0, 0, off) + name
    cd_off = len(out)
    out += cd + struct.pack("<IHHHHIIH", 0x06054B50, 0, 0, len(members), len(members), len(cd), cd_off, 0)
    return bytes(out), {"r1": r1}


def selftest(workdir: str) -> None:
    sid = "999"
    blob, truth = _synthetic_zip(sid)
    size = len(blob)
    tail_start = max(0, size - 8192)
    plan = resolve(blob[tail_start:], tail_start, size, sid)
    row = dict(plan)
    row["etag"] = '"x"'
    a = blob[row["range_a_start"]:row["range_a_end"] + 1]
    b = blob[row["acqus_off"]:row["acqus_end"] + 1]
    r1, procs, acqus = decode_sample(a, b, row)
    if r1 != truth["r1"]:
        raise SystemExit("selftest FAILED: 1r mismatch")
    v = param_verdict(procs, acqus)
    if not v["ok"] or v["nc_proc"] != 12:
        raise SystemExit(f"selftest FAILED: verdict {v}")
    r1_stats(r1)
    # Corruption must be caught.
    bad = bytearray(a)
    bad[1000] ^= 0xFF
    try:
        decode_sample(bytes(bad), b, row)
    except (Bad, zlib.error):
        pass
    else:
        raise SystemExit("selftest FAILED: corrupted range accepted")
    try:
        r1_stats(b"\x00" * R1_BYTES)
    except Bad:
        pass
    else:
        raise SystemExit("selftest FAILED: degenerate 1r accepted")
    os.makedirs(workdir, exist_ok=True)
    print(f"selftest ok: synthetic ZIP {size} bytes, 1r round-trip byte-exact, corruption and degenerate 1r rejected")


# ---------------------------------------------------------------------- CLI

ERRORS = (Bad, zlib.error, KeyError, ValueError, IndexError, struct.error, UnicodeDecodeError, OSError)


def _read_ids(path: str) -> list[str]:
    return [l.strip() for l in open(path, encoding="utf-8") if l.strip()]


def _write_json(path: str, obj: dict) -> None:
    with open(path + ".tmp", "w", encoding="utf-8") as fh:
        fh.write(json.dumps(obj, sort_keys=True) + "\n")
    os.replace(path + ".tmp", path)


def _drop(*paths: str) -> None:
    for p in paths:
        try:
            os.remove(p)
        except FileNotFoundError:
            pass


def resolve_one(d: str, sid: str) -> dict:
    h = parse_headers(f"{d}/{sid}.tail.hdr")
    m = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", h.get("content-range", ""))
    if h["_status"] != 206 or not m:
        raise Bad(f"tail response {h['_status']} {h.get('content-range')}")
    start, end, size = map(int, m.groups())
    tail = open(f"{d}/{sid}.tail", "rb").read()
    if end != size - 1 or len(tail) != end - start + 1:
        raise Bad("tail is not a complete suffix range")
    plan = resolve(tail, start, size, sid)
    plan["etag"] = h.get("etag", "")
    if not plan["etag"]:
        raise Bad("no ETag")
    return plan


def params_one(d: str, sid: str) -> dict:
    plan = json.loads(open(f"{d}/{sid}.plan.json", encoding="utf-8").read())
    check_range_headers(f"{d}/{sid}.procs.hdr", plan["procs_off"], plan["procs_end"], plan["zip_bytes"], plan["etag"])
    check_range_headers(f"{d}/{sid}.acqus.hdr", plan["acqus_off"], plan["acqus_end"], plan["zip_bytes"], plan["etag"])
    pb, ab = open(f"{d}/{sid}.procs", "rb").read(), open(f"{d}/{sid}.acqus", "rb").read()
    procs = decode_member(pb, 0, f"{sid}/pdata/1/procs", plan["procs_csz"], plan["procs_usz"], int(plan["procs_crc"], 16), len(pb) - 1)
    acqus = decode_member(ab, 0, f"{sid}/acqus", plan["acqus_csz"], plan["acqus_usz"], int(plan["acqus_crc"], 16), len(ab) - 1)
    return param_verdict(jcamp(procs.decode("latin-1")), jcamp(acqus.decode("latin-1")))


def member_one(d: str, row: dict) -> dict:
    sid = row["id"]
    check_range_headers(f"{d}/{sid}.a.hdr", row["range_a_start"], row["range_a_end"], row["zip_bytes"], row["etag"])
    check_range_headers(f"{d}/{sid}.b.hdr", row["acqus_off"], row["acqus_end"], row["zip_bytes"], row["etag"])
    r1, procs, acqus = decode_sample(open(f"{d}/{sid}.a", "rb").read(), open(f"{d}/{sid}.b", "rb").read(), row)
    v = param_verdict(procs, acqus)
    if not v["ok"]:
        raise Bad(f"selection rule failed: {v['reasons']}")
    return {"id": sid, "nc_proc": v["nc_proc"], "sfo1": v["sfo1"], **r1_stats(r1)}


def _cfg_segment(url: str, rng: str, out: str) -> str:
    return (f'url = "{url}"\nrange = "{rng}"\noutput = "{out}"\ndump-header = "{out}.hdr"\n'
            'fail\nsilent\nshow-error\nretry = 10\nretry-delay = 5\nretry-all-errors\n'
            'connect-timeout = 60\nspeed-limit = 1024\nspeed-time = 120\n'
            'user-agent = "openzl-public-datasets-collection/1.0"\n')


def write_cfg(stage: str, d: str, ids: list[str], base: str, prefix: str, chunks: int, members: dict | None) -> int:
    segs = []
    for sid in ids:
        url = f"{base}/{sid}.zip"
        if stage == "tail":
            if not os.path.exists(f"{d}/{sid}.plan.json"):
                segs.append(_cfg_segment(url, "-8192", f"{d}/{sid}.tail"))
        elif stage == "params":
            if os.path.exists(f"{d}/{sid}.plan.json") and not os.path.exists(f"{d}/{sid}.verdict.json"):
                p = json.loads(open(f"{d}/{sid}.plan.json", encoding="utf-8").read())
                segs.append(_cfg_segment(url, f"{p['procs_off']}-{p['procs_end']}", f"{d}/{sid}.procs"))
                segs.append(_cfg_segment(url, f"{p['acqus_off']}-{p['acqus_end']}", f"{d}/{sid}.acqus"))
        elif stage == "ranges":
            if not os.path.exists(f"{d}/{sid}.ok.json"):
                r = members[sid]
                segs.append(_cfg_segment(url, f"{r['range_a_start']}-{r['range_a_end']}", f"{d}/{sid}.a"))
                segs.append(_cfg_segment(url, f"{r['acqus_off']}-{r['acqus_end']}", f"{d}/{sid}.b"))
        else:
            raise Bad(f"unknown stage {stage}")
    for old in _glob_cfg(prefix):
        os.remove(old)
    if not segs:
        return 0
    chunks = max(1, min(chunks, len(segs)))
    per = -(-len(segs) // chunks)
    for k in range(chunks):
        part = segs[k * per:(k + 1) * per]
        if part:
            with open(f"{prefix}.{k}.cfg", "w", encoding="utf-8") as fh:
                fh.write("next\n".join(part))
    return len(segs)


def _glob_cfg(prefix: str) -> list[str]:
    d, base = os.path.split(prefix)
    return [os.path.join(d, f) for f in os.listdir(d or ".") if f.startswith(base + ".") and f.endswith(".cfg")]


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("selftest"); s.add_argument("--workdir", required=True)
    s = sub.add_parser("cfg")
    for k in ("--stage", "--dir", "--ids", "--base", "--out-prefix"):
        s.add_argument(k, required=True)
    s.add_argument("--members", default=""); s.add_argument("--chunks", type=int, default=4)
    s = sub.add_parser("resolve-all"); s.add_argument("--dir", required=True); s.add_argument("--ids", required=True)
    s = sub.add_parser("params-all"); s.add_argument("--dir", required=True); s.add_argument("--ids", required=True)
    s = sub.add_parser("member-all"); s.add_argument("--dir", required=True); s.add_argument("--members", required=True)
    args = ap.parse_args()
    if args.cmd == "selftest":
        selftest(args.workdir)
        return 0
    if args.cmd == "cfg":
        members = read_members(args.members) if args.members else None
        ids = list(members) if args.stage == "ranges" else _read_ids(args.ids)
        n = write_cfg(args.stage, args.dir, ids, args.base, args.out_prefix, args.chunks, members)
        print(f"segments={n}")
        return 0
    d = args.dir
    pending = 0
    if args.cmd == "resolve-all":
        for sid in _read_ids(args.ids):
            if os.path.exists(f"{d}/{sid}.plan.json"):
                continue
            try:
                _write_json(f"{d}/{sid}.plan.json", resolve_one(d, sid))
            except ERRORS as exc:
                pending += 1
                if os.path.exists(f"{d}/{sid}.tail.hdr"):
                    print(f"invalid tail {sid}: {exc}", file=sys.stderr)
                _drop(f"{d}/{sid}.tail", f"{d}/{sid}.tail.hdr")
    elif args.cmd == "params-all":
        for sid in _read_ids(args.ids):
            if os.path.exists(f"{d}/{sid}.verdict.json") or not os.path.exists(f"{d}/{sid}.plan.json"):
                pending += not os.path.exists(f"{d}/{sid}.verdict.json")
                continue
            try:
                _write_json(f"{d}/{sid}.verdict.json", params_one(d, sid))
            except ERRORS as exc:
                pending += 1
                if os.path.exists(f"{d}/{sid}.procs.hdr") and os.path.exists(f"{d}/{sid}.acqus.hdr"):
                    print(f"invalid params {sid}: {exc}", file=sys.stderr)
                _drop(*(f"{d}/{sid}.{s}" for s in ("procs", "procs.hdr", "acqus", "acqus.hdr")))
    elif args.cmd == "member-all":
        for sid, row in read_members(args.members).items():
            ok = f"{d}/{sid}.ok.json"
            if os.path.exists(ok):
                continue
            try:
                _write_json(ok, member_one(d, row))
            except ERRORS as exc:
                pending += 1
                if os.path.exists(f"{d}/{sid}.a.hdr") and os.path.exists(f"{d}/{sid}.b.hdr"):
                    print(f"invalid ranges {sid}: {exc}", file=sys.stderr)
                _drop(*(f"{d}/{sid}.{s}" for s in ("a", "a.hdr", "b", "b.hdr")))
    print(f"pending={pending}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
