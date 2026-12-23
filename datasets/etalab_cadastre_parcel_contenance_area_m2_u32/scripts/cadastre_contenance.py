#!/usr/bin/env python3
"""Etalab cadastre parcel contenance (u32) helper: download validation, build, verify.

Pure standard library. Network I/O is done by download.sh with curl; this
module only parses files that curl already fetched.

Subcommands
  check-selection LISTING_HTML SOURCES_TSV
  check-license API_JSON
  check-headers HEADERS START END TOTAL
  check-tail TAIL_FILE HEADERS SOURCES_TSV CODE
  check-range RANGE_FILE SOURCES_TSV CODE
  build  --data-root D --sources S
  verify --data-root D --sources S
  selftest
"""
from __future__ import annotations

import argparse
import array
import hashlib
import json
import re
import struct
import sys
import zlib
from pathlib import Path

DATASET_ID = "etalab_cadastre_parcel_contenance_area_m2_u32"
SERIES_ID = "cadastre_parcel_contenance_m2_u32"
VINTAGE = "2026-09-01"
MEMBER_NAME = "parcelles.dbf"
LOCAL_FLAG = 0x0808  # bit 3 data descriptor + bit 11 UTF-8
FIELD = b"contenance"
FIELD_TYPE = "N"
FIELD_LEN = 12
FIELD_DEC = 0
COMMUNE_FIELD = b"commune"  # used only to measure (not change) the native record order
COMMUNE_LEN = 5
U32_MAX = 0xFFFFFFFF
CHUNK = 1 << 20


# ---------------------------------------------------------------- sources
def read_sources(path: Path) -> list[dict]:
    lines = path.read_text(encoding="utf-8").splitlines()
    header = lines[0].split("\t")
    rows = []
    for line in lines[1:]:
        if not line.strip():
            continue
        row = dict(zip(header, line.split("\t")))
        for key in ("zip_bytes", "member_compressed_bytes", "member_uncompressed_bytes", "range_end"):
            row[key] = int(row[key])
        rows.append(row)
    return rows


def source_row(path: Path, code: str) -> dict:
    rows = [r for r in read_sources(path) if r["departement"] == code]
    if len(rows) != 1:
        raise SystemExit(f"departement {code!r} not pinned exactly once in {path}")
    return rows[0]


def metropolitan_selection(codes: list[str]) -> tuple[list[str], list[str]]:
    """Every 2nd metropolitan departement code (2A/2B included, DOM excluded) in sorted order."""
    metro = sorted(c for c in codes if re.fullmatch(r"\d\d|2[AB]", c) and c not in ("00", "20"))
    return metro[0::2], metro


# ---------------------------------------------------------------- download checks
def cmd_check_selection(listing: Path, sources: Path) -> None:
    text = listing.read_text(encoding="utf-8", errors="replace")
    codes = sorted(set(re.findall(rf"/etalab-cadastre/{VINTAGE}/shp/departements/([0-9AB]+)/", text)))
    selection, metro = metropolitan_selection(codes)
    if len(metro) != 96:
        raise SystemExit(f"expected 96 metropolitan departements in listing, found {len(metro)}")
    pinned = [r["departement"] for r in read_sources(sources)]
    if pinned != selection:
        raise SystemExit(f"pinned selection drifted from every-2nd rule: pinned={pinned} rule={selection}")
    print(f"selection_check=ok listed={len(codes)} metropolitan={len(metro)} selected={len(selection)}")


def cmd_check_license(api_json: Path) -> None:
    record = json.loads(api_json.read_text(encoding="utf-8"))
    if record.get("slug") != "cadastre" or record.get("id") != "59b0020ec751df07d5f13bcf":
        raise SystemExit(f"unexpected data.gouv.fr dataset identity: {record.get('id')!r} {record.get('slug')!r}")
    if record.get("license") != "fr-lo":
        raise SystemExit(f"data.gouv.fr license changed: {record.get('license')!r}")
    urls = [str(r.get("url", "")) for r in record.get("resources", [])]
    if not any("cadastre.data.gouv.fr/datasets/cadastre-etalab" in u for u in urls):
        raise SystemExit("dataset no longer points to cadastre.data.gouv.fr/datasets/cadastre-etalab")
    print("license_check=ok dataset=cadastre license=fr-lo (Licence Ouverte / Open Licence)")


def final_response(headers_text: str) -> str:
    parts = [p for p in re.split(r"(?=^HTTP/)", headers_text, flags=re.MULTILINE) if p.strip()]
    # skip proxy CONNECT responses and redirects; keep the last one
    return parts[-1] if parts else ""


def parse_content_range(headers: Path) -> tuple[int, int, int, int]:
    final = final_response(headers.read_text(encoding="iso-8859-1"))
    status = re.search(r"^HTTP/\S+\s+(\d+)", final, flags=re.MULTILINE)
    rng = re.search(r"^Content-Range:\s*bytes\s+(\d+)-(\d+)/(\d+)\s*$", final, flags=re.IGNORECASE | re.MULTILINE)
    if not status or not rng:
        raise SystemExit(f"no 206 Content-Range in final response of {headers}")
    return (int(status.group(1)),) + tuple(int(x) for x in rng.groups())


def cmd_check_headers(headers: Path, start: int, end: int, total: int) -> None:
    status, a, b, t = parse_content_range(headers)
    if status != 206 or a != start or t != total or b != end:
        raise SystemExit(f"range response mismatch: status={status} got={a}-{b}/{t} want={start}-{end}/{total}")
    print(f"range_headers=ok {a}-{b}/{t}")


def parse_central_directory(tail: bytes, tail_offset: int) -> list[dict]:
    eocd = tail.rfind(b"PK\x05\x06")
    if eocd < 0:
        raise SystemExit("end of central directory not found in tail")
    _, disk, cd_disk, n_disk, n_total, cd_size, cd_off, _ = struct.unpack_from("<IHHHHIIH", tail, eocd)
    if disk != 0 or cd_disk != 0 or n_disk != n_total:
        raise SystemExit("multi-disk ZIP not supported")
    start = cd_off - tail_offset
    if start < 0 or start + cd_size > eocd:
        raise SystemExit("central directory not inside fetched tail")
    entries = []
    p = start
    for _ in range(n_total):
        f = struct.unpack_from("<IHHHHHHIIIHHHHHII", tail, p)
        if f[0] != 0x02014B50:
            raise SystemExit("bad central directory entry signature")
        nl, el, cl = f[10], f[11], f[12]
        entries.append(
            dict(name=tail[p + 46 : p + 46 + nl].decode("utf-8"), flag=f[3], method=f[4], crc=f[7],
                 csize=f[8], usize=f[9], offset=f[16])
        )
        p += 46 + nl + el + cl
    return entries


def cmd_check_tail(tail_file: Path, headers: Path, sources: Path, code: str) -> None:
    row = source_row(sources, code)
    status, a, b, total = parse_content_range(headers)
    tail = tail_file.read_bytes()
    if status != 206 or total != row["zip_bytes"] or b != total - 1 or len(tail) != b - a + 1:
        raise SystemExit(
            f"dep {code}: zip size drifted or bad tail response: status={status} range={a}-{b}/{total} "
            f"pinned_zip_bytes={row['zip_bytes']}"
        )
    entries = parse_central_directory(tail, a)
    dbf = [e for e in entries if e["name"] == MEMBER_NAME]
    if len(dbf) != 1 or entries[0]["name"] != MEMBER_NAME:
        raise SystemExit(f"dep {code}: {MEMBER_NAME} is not the unique first ZIP entry")
    e = dbf[0]
    want = (8, 0, int(row["member_crc32"], 16), row["member_compressed_bytes"], row["member_uncompressed_bytes"])
    got = (e["method"], e["offset"], e["crc"], e["csize"], e["usize"])
    if got != want:
        raise SystemExit(f"dep {code}: central directory drifted: got={got} pinned={want}")
    print(f"central_directory=ok dep={code} zip_bytes={total} crc32={e['crc']:08x} csize={e['csize']} usize={e['usize']}")


def iter_member(range_file: Path, row: dict):
    """Yield decompressed chunks of the DBF member from a 0..range_end ZIP prefix; checks CRC/size."""
    data = range_file.read_bytes()
    if len(data) != row["range_end"] + 1:
        raise SystemExit(f"{range_file}: size {len(data)} != pinned {row['range_end'] + 1}")
    sig, _ver, flag, method, _t, _d, _crc, _cs, _us, nl, el = struct.unpack_from("<IHHHHHIIIHH", data, 0)
    name = data[30 : 30 + nl].decode("utf-8", errors="replace")
    if sig != 0x04034B50 or name != MEMBER_NAME or method != 8 or flag != LOCAL_FLAG:
        raise SystemExit(f"{range_file}: unexpected local header sig={sig:#x} name={name!r} method={method} flag={flag:#x}")
    start = 30 + nl + el
    if start + row["member_compressed_bytes"] != len(data):
        raise SystemExit(f"{range_file}: compressed member does not end at range end")
    dec = zlib.decompressobj(-zlib.MAX_WBITS)
    crc = 0
    total = 0
    view = memoryview(data)[start:]
    for off in range(0, len(view), CHUNK):
        out = dec.decompress(view[off : off + CHUNK])
        if out:
            crc = zlib.crc32(out, crc)
            total += len(out)
            yield out
    out = dec.flush()
    if out:
        crc = zlib.crc32(out, crc)
        total += len(out)
        yield out
    if not dec.eof or dec.unused_data:
        raise SystemExit(f"{range_file}: DEFLATE stream did not end exactly at member end")
    if total != row["member_uncompressed_bytes"] or crc != int(row["member_crc32"], 16):
        raise SystemExit(f"{range_file}: inflated member mismatch bytes={total} crc32={crc:08x}")


def parse_dbf_header(head: bytes) -> dict:
    if len(head) < 32 or head[0] != 0x03:
        raise SystemExit(f"not a dBASE III table (version byte {head[:1].hex()})")
    nrec, hlen, rlen = struct.unpack_from("<IHH", head, 4)
    if len(head) < hlen:
        raise SystemExit("DBF header truncated")
    fields = []
    p = 32
    off = 1  # deletion flag byte
    while head[p] != 0x0D:
        name = head[p : p + 11].split(b"\0", 1)[0]
        ftype = chr(head[p + 11])
        flen = head[p + 16]
        fdec = head[p + 17]
        fields.append(dict(name=name, type=ftype, length=flen, decimals=fdec, offset=off))
        off += flen
        p += 32
        if p >= hlen:
            raise SystemExit("DBF field descriptor terminator missing")
    if off != rlen:
        raise SystemExit(f"DBF record length {rlen} != sum of field lengths {off}")
    matches = [f for f in fields if f["name"] == FIELD]
    if len(matches) != 1:
        raise SystemExit(f"DBF field {FIELD!r} missing or duplicated: {[f['name'] for f in fields]}")
    f = matches[0]
    if (f["type"], f["length"], f["decimals"]) != (FIELD_TYPE, FIELD_LEN, FIELD_DEC):
        raise SystemExit(f"contenance descriptor changed: {f}")
    return dict(nrec=nrec, hlen=hlen, rlen=rlen, field_offset=f["offset"], fields=fields)


def cmd_check_range(range_file: Path, sources: Path, code: str) -> None:
    row = source_row(sources, code)
    head = b""
    total = 0
    last = b""
    for chunk in iter_member(range_file, row):
        if len(head) < 4096:
            head += chunk[: 4096 - len(head)]
        total += len(chunk)
        last = chunk[-1:]
    info = parse_dbf_header(head)
    if info["hlen"] + info["nrec"] * info["rlen"] + 1 != total or last != b"\x1a":
        raise SystemExit(f"dep {code}: DBF size/terminator inconsistent with header")
    print(
        f"range_validation=ok dep={code} usize={total} nrec={info['nrec']} hlen={info['hlen']} "
        f"rlen={info['rlen']} contenance_offset={info['field_offset']}"
    )


# ---------------------------------------------------------------- value policy (build path)
DIGITS = frozenset(b"0123456789")


def parse_contenance_build(raw: bytes) -> int | None:
    """Text up to the first NUL, spaces stripped. '' or '.' -> null; digits with optional trailing '.' -> int."""
    text, _, rest = raw.partition(b"\0")
    if rest.strip(b"\0"):
        raise SystemExit(f"non-NUL bytes after NUL padding in contenance field: {raw!r}")
    text = text.strip(b" ")
    if text.endswith(b"."):
        text = text[:-1]
    if not text:
        return None
    if not set(text) <= DIGITS:
        raise SystemExit(f"unexpected contenance text {raw!r}")
    value = int(text)
    if value > U32_MAX:
        raise SystemExit(f"contenance {value} exceeds uint32")
    return value


def member_records(range_file: Path, row: dict):
    """Yield (header_info, record_bytes) in native DBF order using a streaming buffer."""
    buf = bytearray()
    info = None
    pos = 0
    emitted = 0
    for chunk in iter_member(range_file, row):
        buf += chunk
        if info is None:
            if len(buf) < 4096:
                continue
            info = parse_dbf_header(bytes(buf[:4096]))
            pos = info["hlen"]
        rlen = info["rlen"]
        while emitted < info["nrec"] and pos + rlen <= len(buf):
            yield info, bytes(buf[pos : pos + rlen])
            pos += rlen
            emitted += 1
        del buf[:pos]
        pos = 0
    if info is None:
        info = parse_dbf_header(bytes(buf))
        pos = info["hlen"]
        while emitted < info["nrec"]:
            yield info, bytes(buf[pos : pos + info["rlen"]])
            pos += info["rlen"]
            emitted += 1
        del buf[:pos]
    if emitted != info["nrec"] or bytes(buf) != b"\x1a":
        raise SystemExit(f"{range_file}: record stream ended inconsistently ({emitted}/{info['nrec']}, tail={bytes(buf)[:8]!r})")


def range_path(data_root: Path, code: str) -> Path:
    return data_root / "downloads" / DATASET_ID / f"cadastre-{code}-parcelles-shp.zip.dbf-range"


def sample_rel(code: str) -> str:
    return f"samples/{DATASET_ID}/{SERIES_ID}/cadastre_{VINTAGE}_dep{code}_parcelles_contenance.u32le.bin"


def cmd_build(data_root: Path, sources: Path) -> None:
    if sys.byteorder != "little":
        raise SystemExit("build expects a little-endian host for array('I')")
    if array.array("I").itemsize != 4:
        raise SystemExit("array('I') is not 32-bit on this platform")
    rows = read_sources(sources)
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    out_dir.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*.bin"):
        stale.unlink()
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    index_rows = []
    for row in rows:
        code = row["departement"]
        values = array.array("I")
        nrec = deleted = nulls = 0
        commune_changes = 0
        prev_commune = None
        info = None
        coff = None
        for info, rec in member_records(range_path(data_root, code), row):
            if coff is None:
                cf = [f for f in info["fields"] if f["name"] == COMMUNE_FIELD]
                if len(cf) != 1 or cf[0]["type"] != "C" or cf[0]["length"] != COMMUNE_LEN:
                    raise SystemExit(f"dep {code}: commune descriptor missing or changed")
                coff = cf[0]["offset"]
            nrec += 1
            commune = rec[coff : coff + COMMUNE_LEN]
            if prev_commune is not None and commune != prev_commune:
                commune_changes += 1
            prev_commune = commune
            flag = rec[0]
            if flag == 0x2A:
                deleted += 1
                continue
            if flag != 0x20:
                raise SystemExit(f"dep {code}: unexpected deletion flag {flag:#x}")
            off = info["field_offset"]
            v = parse_contenance_build(rec[off : off + FIELD_LEN])
            if v is None:
                nulls += 1
                continue
            values.append(v)
        if info is None or nrec != info["nrec"] or len(values) + nulls + deleted != nrec:
            raise SystemExit(f"dep {code}: accounting mismatch")
        if len(values) < 1000:
            raise SystemExit(f"dep {code}: only {len(values)} values")
        payload = values.tobytes()
        rel = sample_rel(code)
        (data_root / rel).write_bytes(payload)
        index_rows.append(
            dict(
                dataset_id=DATASET_ID, series_id=SERIES_ID, sample_path=rel, numeric_kind="uint", bit_width=32,
                endianness="little", element_size_bytes=4, sample_size_bytes=len(payload), value_count=len(values),
                departement=code, vintage=VINTAGE, source_member=MEMBER_NAME, source_records=nrec,
                deleted_records=deleted, null_values=nulls, zero_values=values.count(0),
                min=min(values), max=max(values), values_above_u16=sum(1 for v in values if v > 0xFFFF),
                commune_changes=commune_changes, commune_change_rate=round(commune_changes / (nrec - 1), 6),
                sha256=hashlib.sha256(payload).hexdigest(),
            )
        )
        print(f"dep={code} records={nrec} kept={len(values)} nulls={nulls} deleted={deleted} "
              f"min={min(values)} max={max(values)} bytes={len(payload)} "
              f"commune_change_rate={commune_changes / (nrec - 1):.4f}", flush=True)
    with index_path.open("w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    stats = dict(
        dataset_id=DATASET_ID, vintage=VINTAGE, samples=len(index_rows),
        source_records=sum(r["source_records"] for r in index_rows),
        values=sum(r["value_count"] for r in index_rows),
        null_values=sum(r["null_values"] for r in index_rows),
        deleted_records=sum(r["deleted_records"] for r in index_rows),
        total_size_bytes=sum(r["sample_size_bytes"] for r in index_rows),
        commune_change_rate_min=min(r["commune_change_rate"] for r in index_rows),
        commune_change_rate_max=max(r["commune_change_rate"] for r in index_rows),
        per_departement={r["departement"]: dict(
            source_records=r["source_records"], null_values=r["null_values"], deleted_records=r["deleted_records"],
            zero_values=r["zero_values"], max=r["max"], commune_change_rate=r["commune_change_rate"],
        ) for r in index_rows},
    )
    stats_path.write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print("build_summary " + json.dumps(stats, sort_keys=True))


# ---------------------------------------------------------------- verify (independent path)
VERIFY_RE = re.compile(rb" *([0-9]*)\.? *\x00*")


def parse_contenance_verify(raw: bytes) -> int | None:
    m = VERIFY_RE.fullmatch(raw)
    if not m:
        raise SystemExit(f"verify: unexpected contenance field {raw!r}")
    digits = m.group(1)
    return int(digits) if digits else None


def cmd_verify(data_root: Path, sources: Path) -> None:
    rows = read_sources(sources)
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    index = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if [r["departement"] for r in index] != [r["departement"] for r in rows]:
        raise SystemExit("index departements do not match pinned sources")
    on_disk = sorted(p.name for p in (data_root / "samples" / DATASET_ID / SERIES_ID).glob("*.bin"))
    if on_disk != sorted(Path(r["sample_path"]).name for r in index):
        raise SystemExit("sample directory contains files not listed in the index (or misses some)")
    total_values = 0
    total_bytes = 0
    above = 0
    for row, entry in zip(rows, index):
        code = row["departement"]
        member = b"".join(iter_member(range_path(data_root, code), row))
        nrec, hlen, rlen = struct.unpack_from("<IHH", member, 4)
        # locate the field independently of the build parser: walk descriptors by name
        off = 1
        foff = None
        coff = None
        for p in range(32, hlen - 1, 32):
            if member[p] == 0x0D:
                break
            name = member[p : p + 11].rstrip(b"\0")
            if name == COMMUNE_FIELD:
                if member[p + 11 : p + 12] != b"C" or member[p + 16] != COMMUNE_LEN:
                    raise SystemExit(f"dep {code}: commune descriptor changed")
                coff = off
            if name == FIELD:
                if member[p + 11 : p + 12] != b"N" or member[p + 16] != FIELD_LEN or member[p + 17] != 0:
                    raise SystemExit(f"dep {code}: contenance descriptor changed")
                foff = off
            off += member[p + 16]
        if foff is None or coff is None or off != rlen or len(member) != hlen + nrec * rlen + 1:
            raise SystemExit(f"dep {code}: DBF layout invalid")
        expected = []
        nulls = deleted = 0
        for i in range(nrec):
            base = hlen + i * rlen
            flag = member[base]
            if flag == 42:
                deleted += 1
                continue
            if flag != 32:
                raise SystemExit(f"dep {code}: bad deletion flag")
            v = parse_contenance_verify(member[base + foff : base + foff + FIELD_LEN])
            if v is None:
                nulls += 1
            else:
                if v > U32_MAX:
                    raise SystemExit(f"dep {code}: value exceeds uint32")
                expected.append(v)
        communes = [member[hlen + i * rlen + coff : hlen + i * rlen + coff + COMMUNE_LEN] for i in range(nrec)]
        changes = sum(1 for a, b in zip(communes, communes[1:]) if a != b)
        del communes
        payload = (data_root / entry["sample_path"]).read_bytes()
        if len(payload) % 4:
            raise SystemExit(f"dep {code}: sample size not a multiple of 4")
        stored = list(struct.unpack(f"<{len(payload) // 4}I", payload))
        if stored != expected:
            raise SystemExit(f"dep {code}: stored values differ from independent re-derivation")
        if len(expected) + nulls + deleted != nrec:
            raise SystemExit(f"dep {code}: kept + nulls + deleted != nrec")
        n_above = sum(1 for v in stored if v > 0xFFFF)
        checks = dict(
            dataset_id=DATASET_ID, series_id=SERIES_ID, numeric_kind="uint", bit_width=32, endianness="little",
            element_size_bytes=4, sample_size_bytes=len(payload), value_count=len(stored), source_records=nrec,
            null_values=nulls, deleted_records=deleted, min=min(stored), max=max(stored),
            zero_values=stored.count(0), values_above_u16=n_above, sha256=hashlib.sha256(payload).hexdigest(),
            commune_changes=changes, commune_change_rate=round(changes / (nrec - 1), 6),
        )
        for k, v in checks.items():
            if entry.get(k) != v:
                raise SystemExit(f"dep {code}: index field {k}={entry.get(k)!r} != recomputed {v!r}")
        distinct = len(set(stored))
        if len(stored) < 1000 or distinct < 100 or max(stored) == min(stored):
            raise SystemExit(f"dep {code}: degenerate series (n={len(stored)} distinct={distinct})")
        top = max(stored.count(v) for v in set(stored[:2000]))
        if top / len(stored) >= 0.5:
            raise SystemExit(f"dep {code}: one value dominates the series")
        total_values += len(stored)
        total_bytes += len(payload)
        above += n_above
        print(f"verify dep={code} values={len(stored)} nulls={nulls} deleted={deleted} distinct={distinct} "
              f"max={max(stored)} above_u16={n_above} commune_change_rate={changes / (nrec - 1):.4f}", flush=True)
    if above == 0:
        raise SystemExit("no value uses the upper 16 bits: not an honest u32 series")
    print(f"verify_summary samples={len(index)} values={total_values} bytes={total_bytes} above_u16={above}")


# ---------------------------------------------------------------- selftest
def _synthetic_zip(dbf: bytes) -> tuple[bytes, dict]:
    comp = zlib.compressobj(9, zlib.DEFLATED, -15)
    cdata = comp.compress(dbf) + comp.flush()
    crc = zlib.crc32(dbf)
    name = MEMBER_NAME.encode()
    local = struct.pack("<IHHHHHIIIHH", 0x04034B50, 20, LOCAL_FLAG, 8, 0, 0, 0, 0, 0, len(name), 0) + name
    blob = local + cdata
    row = dict(departement="99", zip_bytes=0, member=MEMBER_NAME, member_crc32=f"{crc:08x}",
               member_compressed_bytes=len(cdata), member_uncompressed_bytes=len(dbf), range_end=len(blob) - 1)
    return blob, row


def _synthetic_dbf(fields_raw: list[bytes], flags: list[bytes]) -> bytes:
    specs = [(b"id", "C", 14), (b"commune", "C", 5), (b"prefixe", "C", 3), (b"section", "C", 2),
             (b"numero", "C", 4), (b"contenance", "N", 12), (b"created", "D", 8), (b"updated", "D", 8)]
    rlen = 1 + sum(s[2] for s in specs)
    hlen = 32 + 32 * len(specs) + 1
    head = struct.pack("<B3BIHH20x", 3, 126, 9, 29, len(fields_raw), hlen, rlen)
    for name, t, n in specs:
        head += name.ljust(11, b"\0") + t.encode() + b"\0" * 4 + bytes([n, 0]) + b"\0" * 14
    head += b"\x0d"
    body = b""
    for flag, raw in zip(flags, fields_raw):
        body += flag + b"X" * 28 + raw + b"20240101" * 2
    return head + body + b"\x1a"


def cmd_selftest() -> None:
    import tempfile

    raws = [b"33446.".ljust(12, b"\0"), b"          9.", b"           .", b"\0" * 12, b"4294967295.\0",
            b"0.".ljust(12, b"\0"), b"85730.".ljust(12, b"\0"), b"         12."]
    flags = [b" ", b" ", b" ", b" ", b" ", b" ", b"*", b" "]
    want = [33446, 9, 4294967295, 0, 12]
    dbf = _synthetic_dbf(raws, flags)
    blob, row = _synthetic_zip(dbf)
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "x.range"
        p.write_bytes(blob)
        info = parse_dbf_header(dbf)
        assert (info["hlen"], info["rlen"], info["field_offset"]) == (289, 57, 29), info
        got, n_null, n_del = [], 0, 0
        for _info, rec in member_records(p, row):
            if rec[0] == 0x2A:
                n_del += 1
                continue
            v = parse_contenance_build(rec[29:41])
            if v is None:
                n_null += 1
            else:
                got.append(v)
        assert got == want and n_null == 2 and n_del == 1, (got, n_null, n_del)
        vv = [parse_contenance_verify(r) for r, f in zip(raws, flags) if f == b" "]
        assert [v for v in vv if v is not None] == want and vv.count(None) == 2, vv
        for bad in (b"12.5".ljust(12, b"\0"), b"-3.".ljust(12, b"\0"), b"12.\0\0\0\x017\0\0\0\0"):
            for fn in (parse_contenance_build, parse_contenance_verify):
                try:
                    fn(bad)
                except SystemExit:
                    continue
                raise AssertionError(f"{fn.__name__} accepted {bad!r}")
        p.write_bytes(blob[:-1] + bytes([blob[-1] ^ 1]))
        try:
            list(iter_member(p, row))
        except (SystemExit, zlib.error):
            pass
        else:
            raise AssertionError("corrupted member accepted")
    print("selftest=ok")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("check-selection"); s.add_argument("listing", type=Path); s.add_argument("sources", type=Path)
    s = sub.add_parser("check-license"); s.add_argument("api_json", type=Path)
    s = sub.add_parser("check-headers"); s.add_argument("headers", type=Path)
    s.add_argument("start", type=int); s.add_argument("end", type=int); s.add_argument("total", type=int)
    s = sub.add_parser("check-tail"); s.add_argument("tail", type=Path); s.add_argument("headers", type=Path)
    s.add_argument("sources", type=Path); s.add_argument("code")
    s = sub.add_parser("check-range"); s.add_argument("range_file", type=Path)
    s.add_argument("sources", type=Path); s.add_argument("code")
    for name in ("build", "verify"):
        s = sub.add_parser(name); s.add_argument("--data-root", type=Path, required=True)
        s.add_argument("--sources", type=Path, required=True)
    sub.add_parser("selftest")
    a = ap.parse_args()
    if a.cmd == "check-selection":
        cmd_check_selection(a.listing, a.sources)
    elif a.cmd == "check-license":
        cmd_check_license(a.api_json)
    elif a.cmd == "check-headers":
        cmd_check_headers(a.headers, a.start, a.end, a.total)
    elif a.cmd == "check-tail":
        cmd_check_tail(a.tail, a.headers, a.sources, a.code)
    elif a.cmd == "check-range":
        cmd_check_range(a.range_file, a.sources, a.code)
    elif a.cmd == "build":
        cmd_build(a.data_root, a.sources)
    elif a.cmd == "verify":
        cmd_verify(a.data_root, a.sources)
    else:
        cmd_selftest()


if __name__ == "__main__":
    main()
