#!/usr/bin/env python3
"""ZIP helper for pangaea_79ng_apres3_fmcw_chirp_u16 (pure standard library).

Subcommands (called by discover.sh / download.sh):
  selftest                         synthetic ZIP + burst round trip
  check-license META_TXT           PANGAEA ?format=textfile must state CC-BY-4.0
  select TAIL_BIN TSV_OUT          parse EOCD + central directory, derive pinned subset
  compare TSV_A TSV_B              byte-equal check of two selection tables
  check-headers HDR START END      final HTTP block must be 206 with exact Content-Range
  check-member RANGE_FILE TSV NAME validate one fetched member range
  check-set RANGE_DIR TSV          the range directory holds exactly the pinned members
"""
from __future__ import annotations

import datetime as dt
import hashlib
import io
import re
import struct
import sys
import zlib
from pathlib import Path

ARCHIVE_BYTES = 3954445615
ARCHIVE_ETAG = '"66cede68-ebb40d2f"'
CD_OFFSET = 3954099754
CD_SIZE = 345839
CD_ENTRIES = 2812
TAIL_BYTES = ARCHIVE_BYTES - CD_OFFSET  # central directory + 22-byte EOCD
CD_SHA256 = "45bb12589d4ec442ee156a6b8d3d083d3c83b1b89d09864e1eef92b5935a33cb"
PREFIX = "79NG_ApRES3_2018_2020/"
NAME_RE = re.compile(r"^79NG_ApRES3_2018_2020/DATA(\d{4}-\d{2}-\d{2}-\d{4})\.DAT$")
# First burst recorded with Attenuator1=27 dB (the 2018-07-28 .. 2019-03-15 03:37 bursts use 16 dB).
# Located by header probes of the bracketing members; build.sh re-checks every burst header.
REGIME_START = dt.datetime(2019, 3, 15, 9, 37)
STRIDE = 10
EXPECTED_DAT = 2810
EXPECTED_REGIME_DAT = 1890
EXPECTED_SELECTED = 189
BURST_MAGIC = b"\r\n*** Burst Header ***"
COLUMNS = [
    "seq", "member", "timestamp", "lho", "range_start", "range_end", "range_bytes",
    "compressed_size", "uncompressed_size", "crc32",
]


def die(msg: str) -> None:
    raise SystemExit(f"FATAL: {msg}")


def parse_central_directory(tail: bytes, cd_offset_expected: int | None = CD_OFFSET):
    """Return (entries, cd_offset, cd_bytes). Entries: dicts with name/method/flags/crc/cs/us/lho."""
    e = tail.rfind(b"PK\x05\x06")
    if e < 0 or len(tail) - e < 22:
        die("no end-of-central-directory record in tail")
    _sig, disk, cd_disk, n_disk, n_total, cd_size, cd_offset, clen = struct.unpack("<4sHHHHIIH", tail[e:e + 22])
    if disk or cd_disk or n_disk != n_total:
        die("multi-disk ZIP not supported")
    if 0xFFFFFFFF in (cd_size, cd_offset) or n_total == 0xFFFF:
        die("ZIP64 archive not expected here")
    if cd_offset_expected is not None and cd_offset != cd_offset_expected:
        die(f"central directory offset {cd_offset} != pinned {cd_offset_expected}")
    # tail is assumed to start exactly at the central directory offset
    cd = tail[:cd_size]
    if e != cd_size:
        die(f"EOCD at tail offset {e}, expected right after the {cd_size}-byte central directory")
    entries = []
    p = 0
    while p < len(cd):
        if cd[p:p + 4] != b"PK\x01\x02":
            die(f"bad central directory signature at {p}")
        (_s, _vm, _vn, flags, method, _mt, _md, crc, cs, us, nl, el, cl, _dn, _ia, _ea, lho) = struct.unpack(
            "<4sHHHHHHIIIHHHHHII", cd[p:p + 46])
        name = cd[p + 46:p + 46 + nl].decode("utf-8")
        entries.append({"name": name, "method": method, "flags": flags, "crc": crc, "cs": cs, "us": us,
                        "lho": lho, "nl": nl})
        p += 46 + nl + el + cl
    if len(entries) != n_total:
        die(f"central directory holds {len(entries)} entries, EOCD says {n_total}")
    return entries, cd_offset, cd


def derive_selection(entries, cd_offset: int, stride: int = STRIDE, regime_start: dt.datetime = REGIME_START):
    by_lho = sorted(entries, key=lambda x: x["lho"])
    next_lho = {}
    for a, b in zip(by_lho, by_lho[1:]):
        next_lho[a["lho"]] = b["lho"]
    next_lho[by_lho[-1]["lho"]] = cd_offset
    dats = []
    for ent in entries:
        m = NAME_RE.match(ent["name"])
        if not m:
            continue
        ts = dt.datetime.strptime(m.group(1), "%Y-%m-%d-%H%M")
        dats.append((ts, ent))
    n_all = len(dats)
    dats = [x for x in dats if x[0] >= regime_start]
    dats.sort(key=lambda x: (x[0], x[1]["name"]))
    rows = []
    for i, (ts, ent) in enumerate(dats):
        if i % stride:
            continue
        if ent["method"] != 8:
            die(f"{ent['name']}: compression method {ent['method']} != 8 (deflate)")
        start = ent["lho"]
        end = next_lho[start] - 1
        rows.append({
            "seq": len(rows), "member": ent["name"], "timestamp": ts.strftime("%Y-%m-%dT%H:%M"),
            "lho": start, "range_start": start, "range_end": end, "range_bytes": end - start + 1,
            "compressed_size": ent["cs"], "uncompressed_size": ent["us"], "crc32": f"{ent['crc']:08x}",
        })
    return n_all, len(dats), rows


def write_tsv(rows, path: Path) -> None:
    with path.open("w", encoding="utf-8", newline="\n") as f:
        f.write("\t".join(COLUMNS) + "\n")
        for r in rows:
            f.write("\t".join(str(r[c]) for c in COLUMNS) + "\n")


def read_tsv(path: Path):
    lines = path.read_text(encoding="utf-8").splitlines()
    if not lines or lines[0].split("\t") != COLUMNS:
        die(f"{path}: unexpected header")
    rows = []
    for line in lines[1:]:
        vals = line.split("\t")
        r = dict(zip(COLUMNS, vals))
        for c in ("seq", "lho", "range_start", "range_end", "range_bytes", "compressed_size", "uncompressed_size"):
            r[c] = int(r[c])
        rows.append(r)
    return rows


def member_stem(name: str) -> str:
    return name.rsplit("/", 1)[1].rsplit(".", 1)[0]


def inflate_member(blob: bytes, row: dict) -> bytes:
    """Validate a local-header range and return the inflated member bytes."""
    if len(blob) != row["range_bytes"]:
        die(f"{row['member']}: range file has {len(blob)} bytes, expected {row['range_bytes']}")
    if blob[:4] != b"PK\x03\x04":
        die(f"{row['member']}: missing local file header signature")
    _sig, _ver, flags, method, _mt, _md, _crc, _cs, _us, nl, el = struct.unpack("<4sHHHHHIIIHH", blob[:30])
    name = blob[30:30 + nl].decode("utf-8")
    if name != row["member"]:
        die(f"local header name {name!r} != {row['member']!r}")
    if method != 8:
        die(f"{name}: method {method} != 8")
    off = 30 + nl + el
    comp = blob[off:off + row["compressed_size"]]
    d = zlib.decompressobj(-15)
    try:
        raw = d.decompress(comp) + d.flush()
    except zlib.error as exc:
        die(f"{name}: deflate error {exc}")
    if not d.eof:
        die(f"{name}: deflate stream not terminated within the central-directory compressed size")
    if d.unused_data:
        die(f"{name}: deflate stream ended {len(d.unused_data)} bytes early")
    if len(raw) != row["uncompressed_size"]:
        die(f"{name}: inflated {len(raw)} bytes, expected {row['uncompressed_size']}")
    crc = zlib.crc32(raw) & 0xFFFFFFFF
    if f"{crc:08x}" != row["crc32"]:
        die(f"{name}: CRC32 {crc:08x} != {row['crc32']}")
    rest = blob[off + row["compressed_size"]:]
    if flags & 8:
        expect = b"PK\x07\x08" + struct.pack("<III", int(row["crc32"], 16), row["compressed_size"], row["uncompressed_size"])
        if rest not in (expect, expect[4:]):
            die(f"{name}: data descriptor mismatch ({rest[:16].hex()})")
    elif rest:
        die(f"{name}: {len(rest)} unexpected bytes after the deflate data")
    if not raw.startswith(BURST_MAGIC):
        die(f"{name}: inflated member does not start with CRLF + '*** Burst Header ***'")
    return raw


def check_headers(path: Path, start: int, end: int) -> None:
    text = path.read_text(encoding="latin-1")
    blocks = [b for b in re.split(r"\r?\n\r?\n", text) if b.strip().startswith("HTTP/")]
    if not blocks:
        die(f"{path}: no HTTP header block")
    last = blocks[-1]
    status = last.splitlines()[0].split()
    if len(status) < 2 or status[1] != "206":
        die(f"{path}: final status {' '.join(status)} (expected 206)")
    hdrs = {}
    for line in last.splitlines()[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            hdrs[k.strip().lower()] = v.strip()
    want = f"bytes {start}-{end}/{ARCHIVE_BYTES}"
    if hdrs.get("content-range") != want:
        die(f"{path}: Content-Range {hdrs.get('content-range')!r} != {want!r}")
    etag = hdrs.get("etag")
    if etag is not None and etag != ARCHIVE_ETAG:
        die(f"{path}: ETag {etag!r} != pinned {ARCHIVE_ETAG!r} (archive changed upstream)")


def check_license(path: Path) -> None:
    text = path.read_text(encoding="utf-8", errors="replace")
    if "License:\tCreative Commons Attribution 4.0 International (CC-BY-4.0)" not in text:
        die("PANGAEA metadata no longer states 'License: Creative Commons Attribution 4.0 International (CC-BY-4.0)'")
    if "79NG_ApRES3_2018_2020.zip" not in text or "PANGAEA.972062" not in text:
        die("PANGAEA metadata does not list 79NG_ApRES3_2018_2020.zip for PANGAEA.972062")
    if "measurement interval of 6 hours and 20 chirps" not in text:
        die("PANGAEA metadata no longer describes the 2018-2020 folder as 6 hours / 20 chirps")
    print("license=ok CC-BY-4.0 (PANGAEA.972062 textfile)")


# ----------------------------------------------------------------- selftest
def _synthetic_burst(n_sub: int, n_adc: int, seed: int) -> bytes:
    hdr = (f"\r\n*** Burst Header ***\r\nTime stamp=2018-07-28 16:17:0{seed}\r\nNSubBursts={n_sub}\r\n"
           f"Average=0\r\nN_ADC_SAMPLES={n_adc}\r\nnAttenuators=1\r\n*** End Header ***\r\n").encode()
    body = struct.pack(f"<{n_sub * n_adc}H", *[(30000 + 7 * i + seed) & 0xFFFF for i in range(n_sub * n_adc)])
    return hdr + body + b"\r\n"


def selftest() -> None:
    members = {}
    for k, ts in enumerate(["2018-07-28-1617", "2018-07-28-2217", "2018-07-29-0417"]):
        members[f"{PREFIX}DATA{ts}.DAT"] = _synthetic_burst(3, 50, k)
    buf = io.BytesIO()
    import zipfile
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(PREFIX, b"")
        for name, data in reversed(list(members.items())):
            zi = zipfile.ZipInfo(name)
            zi.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(zi, data)
    blob = buf.getvalue()
    e = blob.rfind(b"PK\x05\x06")
    cd_size, cd_offset = struct.unpack("<II", blob[e + 12:e + 20])
    entries, off, _cd = parse_central_directory(blob[cd_offset:], cd_offset)
    n, n_reg, rows = derive_selection(entries, off, stride=2, regime_start=dt.datetime(2018, 1, 1))
    assert n == 3 and n_reg == 3 and [r["member"] for r in rows] == [f"{PREFIX}DATA2018-07-28-1617.DAT", f"{PREFIX}DATA2018-07-29-0417.DAT"], rows
    _n, n_reg2, rows2 = derive_selection(entries, off, stride=1, regime_start=dt.datetime(2018, 7, 28, 22, 0))
    assert n_reg2 == 2 and rows2[0]["member"].endswith("DATA2018-07-28-2217.DAT"), rows2
    for r in rows:
        raw = inflate_member(blob[r["range_start"]:r["range_end"] + 1], r)
        assert raw == members[r["member"]]
    # corrupting one compressed byte must be detected
    r = rows[0]
    bad = bytearray(blob[r["range_start"]:r["range_end"] + 1])
    bad[30 + len(r["member"]) + 40] ^= 0xFF
    try:
        inflate_member(bytes(bad), r)
    except SystemExit:
        pass
    else:
        raise AssertionError("corruption not detected")
    print("selftest=ok (synthetic ZIP: central directory, selection stride, range inflate, CRC)")


def main(argv: list[str]) -> None:
    if not argv:
        die(__doc__)
    cmd = argv[0]
    if cmd == "selftest":
        selftest()
    elif cmd == "check-license":
        check_license(Path(argv[1]))
    elif cmd == "select":
        tail = Path(argv[1]).read_bytes()
        if len(tail) != TAIL_BYTES:
            die(f"tail has {len(tail)} bytes, expected {TAIL_BYTES}")
        sha = hashlib.sha256(tail[:CD_SIZE]).hexdigest()
        if CD_SHA256 != "PINNED_BELOW" and sha != CD_SHA256:
            die(f"central directory SHA-256 {sha} != pinned {CD_SHA256}")
        entries, off, _cd = parse_central_directory(tail)
        if len(entries) != CD_ENTRIES:
            die(f"{len(entries)} entries, expected {CD_ENTRIES}")
        n, n_reg, rows = derive_selection(entries, off)
        if (n, n_reg, len(rows)) != (EXPECTED_DAT, EXPECTED_REGIME_DAT, EXPECTED_SELECTED):
            die(f"{n} DAT members / {n_reg} in regime / {len(rows)} selected, expected "
                f"{EXPECTED_DAT} / {EXPECTED_REGIME_DAT} / {EXPECTED_SELECTED}")
        write_tsv(rows, Path(argv[2]))
        print(f"select=ok cd_sha256={sha} dat_members={n} regime_members={n_reg} selected={len(rows)} "
              f"range_bytes={sum(r['range_bytes'] for r in rows)}")
    elif cmd == "compare":
        a, b = Path(argv[1]).read_bytes(), Path(argv[2]).read_bytes()
        if a != b:
            die(f"re-derived selection {argv[1]} differs from pinned {argv[2]}")
        print("selection=ok (matches pinned members.tsv)")
    elif cmd == "check-headers":
        check_headers(Path(argv[1]), int(argv[2]), int(argv[3]))
    elif cmd == "check-member":
        rows = {r["member"]: r for r in read_tsv(Path(argv[2]))}
        row = rows.get(argv[3]) or die(f"{argv[3]} not pinned")
        raw = inflate_member(Path(argv[1]).read_bytes(), row)
        print(f"member=ok {member_stem(row['member'])} inflated={len(raw)} crc32={row['crc32']}")
    elif cmd == "check-set":
        rows = read_tsv(Path(argv[2]))
        expected = {member_stem(r["member"]) + ".zipmember": r["range_bytes"] for r in rows}
        present = {p.name: p.stat().st_size for p in Path(argv[1]).glob("*.zipmember")}
        if present != expected:
            die(f"range set mismatch: missing={sorted(set(expected) - set(present))[:5]} "
                f"extra={sorted(set(present) - set(expected))[:5]} "
                f"size_diff={[k for k in expected if k in present and present[k] != expected[k]][:5]}")
        print(f"range_set=ok members={len(present)} bytes={sum(present.values())}")
    else:
        die(f"unknown subcommand {cmd}")


if __name__ == "__main__":
    main(sys.argv[1:])
