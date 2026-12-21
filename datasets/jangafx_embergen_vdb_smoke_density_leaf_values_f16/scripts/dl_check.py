"""Validation helpers called by download.sh (parsing only; no network I/O)."""
from __future__ import annotations

import hashlib
import json
import re
import struct
import sys
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import vdb_half  # noqa: E402

ZIP_NAME = "GroundExplosionVDB.zip"
ZIP_SIZE = 694118838
ZIP_SHA256 = "47c2c1d352b3c0dce31e462d09ede9f8bc95b5333ca9764564073b02113dc7b9"
QUICK_KEY = "vm64xg0vta64qgl"
CD_OFFSET = 694089244
CD_SIZE = 29572
CD_ENTRIES = 206
CD_SHA256 = "22c98fa0198a5b0c02e1480db2b1827e35cb1a1c6852f6e01c83e60bb1c0ef4e"
TAIL_START = ZIP_SIZE - 65536


def load_members(path: Path):
    rows = []
    for line in path.read_text().splitlines():
        if not line or line.startswith("#"):
            continue
        name, crc, cs, us, a, b = line.split("\t")
        rows.append({"name": name, "crc32": int(crc, 16), "compressed": int(cs),
                     "uncompressed": int(us), "start": int(a), "end": int(b)})
    return rows


def final_status(headers_path: Path):
    text = headers_path.read_text(encoding="iso-8859-1")
    parts = [p for p in re.split(r"(?=^HTTP/)", text, flags=re.M) if p.strip()]
    final = parts[-1] if parts else ""
    m = re.search(r"^HTTP/\S+\s+(\d+)", final, flags=re.M)
    cr = re.search(r"^content-range:\s*bytes\s+(\d+)-(\d+)/(\d+)", final, flags=re.M | re.I)
    return (int(m.group(1)) if m else 0), (tuple(map(int, cr.groups())) if cr else None)


def cmd_info(path):
    d = json.loads(Path(path).read_text())
    fi = d.get("response", {}).get("file_info") or {}
    if d.get("response", {}).get("result") != "Success":
        raise SystemExit(f"get_info result not Success: {d.get('response', {}).get('result')!r}")
    checks = {"quickkey": QUICK_KEY, "filename": ZIP_NAME, "size": str(ZIP_SIZE),
              "hash": ZIP_SHA256, "privacy": "public", "password_protected": "no"}
    for k, v in checks.items():
        if str(fi.get(k)) != v:
            raise SystemExit(f"get_info {k} changed: {fi.get(k)!r} != {v!r}")
    print(f"get_info_validation=ok file={ZIP_NAME} size={ZIP_SIZE} sha256={ZIP_SHA256}")


def cmd_link(page):
    text = Path(page).read_text(encoding="utf-8", errors="replace")
    pat = r'href="(https://download\d+\.mediafire\.com/[A-Za-z0-9_\-]+/' + QUICK_KEY + "/" + re.escape(ZIP_NAME) + r')"'
    links = sorted(set(re.findall(pat, text)))
    if len(links) == 1:
        print(links[0])
    elif "<title>Just a moment" in text:
        print("CHALLENGE")
    else:
        print("NOLINK")


def cmd_tail(tail, headers, members_path):
    status, cr = final_status(Path(headers))
    if status != 206 or cr != (TAIL_START, ZIP_SIZE - 1, ZIP_SIZE):
        raise SystemExit(f"tail range not honoured: status={status} content-range={cr}")
    d = Path(tail).read_bytes()
    if len(d) != ZIP_SIZE - TAIL_START:
        raise SystemExit(f"tail length {len(d)}")
    i = d.rfind(b"PK\x05\x06")
    if i < 0:
        raise SystemExit("no end-of-central-directory record")
    _, _, _, _, n, cdsize, cdoff, _ = struct.unpack_from("<IHHHHIIH", d, i)
    if (n, cdsize, cdoff) != (CD_ENTRIES, CD_SIZE, CD_OFFSET):
        raise SystemExit(f"EOCD changed: entries={n} size={cdsize} offset={cdoff}")
    cd = d[cdoff - TAIL_START: cdoff - TAIL_START + cdsize]
    sha = hashlib.sha256(cd).hexdigest()
    if sha != CD_SHA256:
        raise SystemExit(f"central directory SHA-256 changed: {sha}")
    entries = []
    p = 0
    for _ in range(n):
        (sig, _, _, fl, meth, _, _, crc, cs, us, nl, el, cl, _, _, _, lho) = struct.unpack_from("<IHHHHHHIIIHHHHHII", cd, p)
        if sig != 0x02014B50:
            raise SystemExit("bad central directory entry signature")
        name = cd[p + 46: p + 46 + nl].decode("utf-8")
        entries.append((name, fl, meth, crc, cs, us, lho))
        p += 46 + nl + el + cl
    offsets = sorted(e[6] for e in entries) + [CD_OFFSET]
    by_name = {e[0]: e for e in entries}
    for m in load_members(Path(members_path)):
        e = by_name.get(m["name"])
        if e is None:
            raise SystemExit(f"pinned member missing from central directory: {m['name']}")
        _, fl, meth, crc, cs, us, lho = e
        nxt = offsets[offsets.index(lho) + 1]
        if (fl, meth, crc, cs, us, lho, nxt - 1) != (0, 8, m["crc32"], m["compressed"], m["uncompressed"], m["start"], m["end"]):
            raise SystemExit(f"pinned member metadata mismatch: {m['name']}")
    print(f"central_directory_validation=ok entries={n} sha256={sha}")


def inflate_member(rng: Path, m: dict) -> bytes:
    payload = rng.read_bytes()
    if len(payload) != m["end"] - m["start"] + 1 or payload[:4] != b"PK\x03\x04":
        raise SystemExit(f"invalid member range payload for {m['name']}")
    (_, _, fl, meth, _, _, crc, cs, us, nl, el) = struct.unpack_from("<IHHHHHIIIHH", payload, 0)
    name = payload[30:30 + nl].decode("utf-8")
    off = 30 + nl + el
    if (name, fl, meth, crc, cs, us) != (m["name"], 0, 8, m["crc32"], m["compressed"], m["uncompressed"]) or off + cs != len(payload):
        raise SystemExit(f"local header mismatch for {m['name']}")
    z = zlib.decompressobj(-zlib.MAX_WBITS)
    out = z.decompress(payload[off:]) + z.flush()
    if not z.eof or z.unused_data or len(out) != us or zlib.crc32(out) & 0xFFFFFFFF != crc:
        raise SystemExit(f"inflate/CRC32 mismatch for {m['name']}")
    return out


def check_vdb(data: bytes, name: str):
    hdr, res = vdb_half.density_grid(data)
    if hdr["version"] != 224:
        raise SystemExit(f"{name}: unexpected VDB file version {hdr['version']}")
    if res["n_leaves"] <= 0:
        raise SystemExit(f"{name}: empty density grid")
    return res


def cmd_member(rng, headers, out, members_path, name):
    m = next((x for x in load_members(Path(members_path)) if x["name"] == name), None)
    if m is None:
        raise SystemExit(f"unknown member {name}")
    status, cr = final_status(Path(headers))
    if status != 206 or cr != (m["start"], m["end"], ZIP_SIZE):
        raise SystemExit(f"member range not honoured: status={status} content-range={cr}")
    data = inflate_member(Path(rng), m)
    if name.endswith(".vdb"):
        res = check_vdb(data, name)
        print(f"member_ok {name} bytes={len(data)} crc32={m['crc32']:08x} leaves={res['n_leaves']}")
    else:
        text = data.decode("utf-8", errors="replace")
        if "CC0" not in text:
            raise SystemExit(f"{name}: CC0 statement not found")
        print(f"member_ok {name} bytes={len(data)} crc32={m['crc32']:08x} cc0=yes")
    Path(out).write_bytes(data)


def cmd_cached(path, members_path, name):
    m = next(x for x in load_members(Path(members_path)) if x["name"] == name)
    data = Path(path).read_bytes()
    if len(data) != m["uncompressed"] or zlib.crc32(data) & 0xFFFFFFFF != m["crc32"]:
        print("STALE")
        return
    print("OK")


def cmd_landing(page):
    text = Path(page).read_text(encoding="utf-8", errors="replace")
    if "licensed as CC0 (Public Domain)" not in text or "GroundExplosionVDB.zip" not in text:
        raise SystemExit("landing page no longer states CC0 or lists GroundExplosionVDB.zip")
    print("landing_validation=ok cc0_statement=present")


if __name__ == "__main__":
    cmd, *args = sys.argv[1:]
    {"info": cmd_info, "link": cmd_link, "tail": cmd_tail, "member": cmd_member,
     "cached": cmd_cached, "landing": cmd_landing}[cmd](*args)
