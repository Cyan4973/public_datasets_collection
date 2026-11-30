#!/usr/bin/env python3
"""Validation helpers for download.sh (pure standard library, no network).

Subcommands:
  metadata <article.json> <rscript>
      Check the 4TU item metadata (CC BY 4.0, DOI, pinned RawCMLdata.zip size
      and computed MD5) and the pinned R conversion script.
  plan <central_directory.bin> <members.tsv> <out_plan.tsv>
      Parse the zip64 central directory fetched by range, and check that every
      pinned member (name, method, sizes, CRC-32, local-header offset, range
      end) matches it exactly. Writes the fetch plan.
  extract <zipentry> <name> <method> <csize> <usize> <crc32hex> <out.csv.gz>
      Validate one fetched local-file-header range, inflate the zip layer,
      check size and CRC-32 against the central directory, check the inner
      gzip magic and the CSV header line, then write the .csv.gz member.
  check <members.tsv> <member_dir>
      Re-check every stored .csv.gz member (size and CRC-32) and write an
      inventory.json.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import struct
import sys
import zlib
from pathlib import Path

ZIP_SIZE = 12_570_246_522
ZIP_MD5 = "66f99c11ab3571137a5448c6abe1ad2a"
ZIP_UUID = "ef14e92c-5847-4958-b535-215c21ca72b8"
CD_OFFSET = 12_569_907_710
CD_SIZE = 338_714
CD_TAIL_SHA256 = "975346a0ca294202ecb151f3625350f2222402179226dde289fcd163c9f28e69"
YEAR = "2014"
EXPECTED_MEMBERS = 333
RSCRIPT_MD5 = "7836268aaaf7c336884ae9ada8075030"
RSCRIPT_SIZE = 10_196
EXPECTED_HEADER = (
    "LINK_ID,SITE_ID,SITE_LAT_SECS,SITE_LON_SECS,FAR_END_SITE_ID,FAR_END_LAT_SECS,"
    "FAR_END_LON_SECS,FREQ,YYYYMMDDHHMMSS,NAME,PERIOD_DURATION,ERR_SEC,ERR_SEC_SEVERE,"
    "RF_INPUT_LEVEL_MIN,RF_INPUT_LEVEL_MAX"
)


def fail(msg: str) -> None:
    print(f"FATAL: {msg}", file=sys.stderr)
    raise SystemExit(1)


def read_members(path: Path) -> list[dict]:
    rows = []
    with path.open(encoding="utf-8") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if not line.strip():
                continue
            rec = dict(zip(header, line.rstrip("\n").split("\t")))
            for key in ("method", "compressed_size", "uncompressed_size", "local_header_offset", "range_end"):
                rec[key] = int(rec[key])
            rows.append(rec)
    return rows


def cmd_metadata(article: Path, rscript: Path) -> None:
    meta = json.loads(article.read_text(encoding="utf-8"))
    lic = meta.get("license") or {}
    if lic.get("name") != "CC BY 4.0" or "creativecommons.org/licenses/by/4.0" not in str(lic.get("url")):
        fail(f"license evidence changed: {lic}")
    if not str(meta.get("doi", "")).lower().startswith("10.4121/be252844-b672-471e-8d69-27269a862ec1"):
        fail(f"DOI changed: {meta.get('doi')}")
    files = {f.get("uuid"): f for f in meta.get("files", [])}
    entry = files.get(ZIP_UUID)
    if not entry or entry.get("name") != "RawCMLdata.zip" or int(entry.get("size", -1)) != ZIP_SIZE:
        fail(f"RawCMLdata.zip entry changed: {entry}")
    if entry.get("computed_md5") != ZIP_MD5:
        fail(f"RawCMLdata.zip computed_md5 changed: {entry.get('computed_md5')}")
    data = rscript.read_bytes()
    if len(data) != RSCRIPT_SIZE or hashlib.md5(data).hexdigest() != RSCRIPT_MD5:
        fail("RawCML_to_RAINLINKFormat.R identity mismatch")
    print(f"metadata ok: license={lic.get('name')} doi={meta.get('doi')} zip_size={ZIP_SIZE} zip_md5={ZIP_MD5}")


def parse_central_directory(blob: bytes) -> dict[str, dict]:
    if len(blob) != ZIP_SIZE - CD_OFFSET:
        fail(f"central-directory tail has {len(blob)} bytes, expected {ZIP_SIZE - CD_OFFSET}")
    if hashlib.sha256(blob).hexdigest() != CD_TAIL_SHA256:
        fail("central-directory tail sha256 mismatch (archive changed?)")
    eocd64 = blob.rfind(b"PK\x06\x06")
    if eocd64 < 0:
        fail("zip64 end-of-central-directory record not found")
    (_, _, _, _, _, _, _, total, cd_size, cd_off) = struct.unpack("<IQHHIIQQQQ", blob[eocd64:eocd64 + 56])
    if cd_off != CD_OFFSET or cd_size != CD_SIZE:
        fail(f"central directory moved: off={cd_off} size={cd_size}")
    out: dict[str, dict] = {}
    pos = 0
    while pos < cd_size:
        if blob[pos:pos + 4] != b"PK\x01\x02":
            fail(f"bad central-directory signature at {pos}")
        (_, _, _, flags, method, _, _, crc, csize, usize, nlen, elen, clen, _, _, _, lho) = struct.unpack(
            "<IHHHHHHIIIHHHHHII", blob[pos:pos + 46])
        name = blob[pos + 46:pos + 46 + nlen].decode("utf-8")
        extra = blob[pos + 46 + nlen:pos + 46 + nlen + elen]
        j = 0
        while j + 4 <= len(extra):
            hid, hsz = struct.unpack("<HH", extra[j:j + 4])
            if hid == 1:
                vals = list(struct.unpack("<" + "Q" * (hsz // 8), extra[j + 4:j + 4 + hsz]))
                if usize == 0xFFFFFFFF:
                    usize = vals.pop(0)
                if csize == 0xFFFFFFFF:
                    csize = vals.pop(0)
                if lho == 0xFFFFFFFF:
                    lho = vals.pop(0)
            j += 4 + hsz
        out[name] = {"method": method, "flags": flags, "crc32": f"{crc:08x}", "compressed_size": csize,
                     "uncompressed_size": usize, "local_header_offset": lho}
        pos += 46 + nlen + elen + clen
    if len(out) != total:
        fail(f"central directory lists {len(out)} entries, EOCD says {total}")
    offsets = sorted(v["local_header_offset"] for v in out.values())
    nxt = {o: (offsets[i + 1] if i + 1 < len(offsets) else CD_OFFSET) for i, o in enumerate(offsets)}
    for v in out.values():
        v["range_end"] = nxt[v["local_header_offset"]] - 1
    return out


def cmd_plan(cd_path: Path, members_path: Path, plan_path: Path) -> None:
    cd = parse_central_directory(cd_path.read_bytes())
    members = read_members(members_path)
    if len(members) != EXPECTED_MEMBERS:
        fail(f"pinned inventory has {len(members)} members, expected {EXPECTED_MEMBERS}")
    total = 0
    lines = []
    for m in members:
        c = cd.get(m["name"])
        if c is None:
            fail(f"pinned member missing from archive: {m['name']}")
        for key in ("method", "compressed_size", "uncompressed_size", "crc32", "local_header_offset", "range_end"):
            if c[key] != m[key]:
                fail(f"{m['name']}: {key} archive={c[key]} pinned={m[key]}")
        if c["method"] not in (0, 8):
            fail(f"{m['name']}: unsupported method {c['method']}")
        total += m["range_end"] - m["local_header_offset"] + 1
        base = m["name"].rsplit("/", 1)[1]
        lines.append("\t".join(str(x) for x in (base, m["name"], m["method"], m["compressed_size"],
                                                m["uncompressed_size"], m["crc32"], m["local_header_offset"],
                                                m["range_end"])))
    others = sorted(n for n in cd if n.startswith(f"RawCMLdata/{YEAR}/NOKIA_FH_") and n not in {m["name"] for m in members})
    if others:
        fail(f"archive has unpinned NOKIA members: {others[:5]}")
    plan_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"plan ok: members={len(members)} range_bytes={total}")


def cmd_extract(entry_path: Path, name: str, method: int, csize: int, usize: int, crc_hex: str, out: Path) -> None:
    blob = entry_path.read_bytes()
    if blob[:4] != b"PK\x03\x04":
        fail(f"{name}: local file header signature missing")
    (_, _, flags, lmethod, _, _, _, _, _, nlen, elen) = struct.unpack("<IHHHHHIIIHH", blob[:30])
    lname = blob[30:30 + nlen].decode("utf-8", "replace")
    if lname != name:
        fail(f"local header name {lname!r} != {name!r}")
    if lmethod != method:
        fail(f"{name}: local method {lmethod} != {method}")
    start = 30 + nlen + elen
    comp = blob[start:start + csize]
    if len(comp) != csize:
        fail(f"{name}: truncated compressed data ({len(comp)} of {csize})")
    if method == 8:
        dec = zlib.decompressobj(-15)
        data = dec.decompress(comp) + dec.flush()
        if not dec.eof:
            fail(f"{name}: deflate stream incomplete")
    else:
        data = comp
    if len(data) != usize:
        fail(f"{name}: inflated size {len(data)} != {usize}")
    if f"{zlib.crc32(data):08x}" != crc_hex:
        fail(f"{name}: CRC-32 mismatch")
    if data[:2] != b"\x1f\x8b":
        fail(f"{name}: inner member is not gzip")
    with gzip.GzipFile(fileobj=__import__("io").BytesIO(data)) as gz:
        head = gz.read(4096).decode("utf-8", "replace")
    first = head.split("\n", 1)[0].rstrip("\r")
    # An empty gzip member (the archive has a few) is allowed; anything non-empty must carry the CSV header.
    if head and first != EXPECTED_HEADER:
        fail(f"{name}: unexpected CSV header {first[:200]!r}")
    tmp = out.with_suffix(out.suffix + ".tmp")
    tmp.write_bytes(data)
    tmp.replace(out)


def cmd_check(members_path: Path, member_dir: Path) -> None:
    members = read_members(members_path)
    inv = {"dataset_id": "tudelft_4tu_nl_cml_nokia_received_power_i8", "archive": "RawCMLdata.zip",
           "archive_size": ZIP_SIZE, "archive_md5": ZIP_MD5, "members": []}
    total = 0
    for m in members:
        base = m["name"].rsplit("/", 1)[1]
        path = member_dir / base
        if not path.is_file():
            fail(f"missing member {base}")
        data = path.read_bytes()
        if len(data) != m["uncompressed_size"] or f"{zlib.crc32(data):08x}" != m["crc32"]:
            fail(f"member {base} size/CRC mismatch")
        total += len(data)
        inv["members"].append({"name": m["name"], "size": len(data), "crc32": m["crc32"]})
    inv["member_count"] = len(members)
    inv["member_bytes"] = total
    (member_dir.parent / "inventory.json").write_text(json.dumps(inv, indent=1) + "\n", encoding="utf-8")
    print(f"check ok: members={len(members)} bytes={total}")


def main() -> None:
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    a = sys.argv[2:]
    if cmd == "metadata" and len(a) == 2:
        cmd_metadata(Path(a[0]), Path(a[1]))
    elif cmd == "plan" and len(a) == 3:
        cmd_plan(Path(a[0]), Path(a[1]), Path(a[2]))
    elif cmd == "extract" and len(a) == 7:
        cmd_extract(Path(a[0]), a[1], int(a[2]), int(a[3]), int(a[4]), a[5], Path(a[6]))
    elif cmd == "check" and len(a) == 2:
        cmd_check(Path(a[0]), Path(a[1]))
    else:
        fail(__doc__ or "usage")


if __name__ == "__main__":
    main()
