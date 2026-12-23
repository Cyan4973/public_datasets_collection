#!/usr/bin/env python3
"""Pure-stdlib helper for the NIST mds2-3979 Evofinder land-1 X3P recipe.

Subcommands (all local-file only; curl does the network I/O in the shell):

  check-record  validate the NERDm RMM record (identity, licence, access level,
                version) and that every pinned GroupX.zip size and SHA-256
                equals the record's values
  check-sha256  check a published GroupX.zip.sha256 file against the pin
  locate        parse the classic EOCD from a fetched archive tail, refuse
                ZIP64, print "<cd_start>\t<cd_end>" (inclusive)
  check-range   validate a 206 response (status, Content-Range, length)
  derive        parse every central directory and derive the selection table
                (one <bullet>_Evo1.x3p per bullet) plus the bullet roster
  compare       require derived tables to equal the pinned ones
  extract       validate one ranged member (local header, deflate boundary,
                CRC-32, size, data descriptor) and the inner X3P (main.xml
                regime, point-data MD5), then write the .x3p
  final-check   re-validate every cached .x3p against the pinned selection
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import re
import struct
import sys
import zipfile
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import x3p  # noqa: E402

DATASET_DOI = "doi:10.18434/mds2-3979"
DATASET_ARK = "ark:/88434/mds2-3979"
LICENSE_URL = "https://www.nist.gov/open/license"
RECORD_VERSION = "1.0.0"

EOCD_SIG = b"PK\x05\x06"
ZIP64_LOCATOR_SIG = b"PK\x06\x07"
CDH = struct.Struct("<IHHHHHHIIIHHHHHII")
LFH = struct.Struct("<IHHHHHIIIHH")

# GroupX/GroupX/<Cset>-<Use>_<BulletID>_Evo1.x3p ; fragment scans are named
# ..._Evo_Fragment<k>.x3p and never match.
SELECT_RE = re.compile(r"^(Group[A-L])/\1/([A-Z]{2}\d{4}-(?:K\d|Q\d?)_+[A-Z]{3})_Evo1\.x3p$")
BULLET_RE = re.compile(r"^(Group[A-L])/\1/([A-Z]{2}\d{4}-(?:K\d|Q\d?)_+[A-Z]{3})_(Evo|Qua)(.*)\.x3p$")

ARCHIVE_HEADER = ["archive", "size_bytes", "sha256", "cd_offset", "cd_size", "cd_entries", "cd_sha256"]
SELECTION_HEADER = ["group", "bullet", "member", "local_header_offset", "range_end",
                    "compressed_size", "uncompressed_size", "crc32"]


def die(msg: str) -> None:
    print(f"FATAL: {msg}", file=sys.stderr)
    sys.exit(1)


def read_tsv(path: Path) -> list[dict]:
    lines = path.read_text(encoding="utf-8").splitlines()
    head = lines[0].split("\t")
    return [dict(zip(head, ln.split("\t"))) for ln in lines[1:] if ln]


def write_tsv(path: Path, header: list[str], rows: list[dict]) -> None:
    with path.open("w", encoding="utf-8") as f:
        f.write("\t".join(header) + "\n")
        for r in rows:
            f.write("\t".join(str(r[h]) for h in header) + "\n")


# ---------------------------------------------------------------- record
def cmd_check_record(a) -> None:
    doc = json.loads(Path(a.record).read_text(encoding="utf-8"))
    if doc.get("ResultCount") != 1:
        die(f"RMM ResultCount={doc.get('ResultCount')} (expected 1)")
    r = doc["ResultData"][0]
    checks = {
        "@id": (r.get("@id"), DATASET_ARK),
        "doi": (r.get("doi"), DATASET_DOI),
        "license": (r.get("license"), LICENSE_URL),
        "accessLevel": (r.get("accessLevel"), "public"),
        "version": (r.get("version"), RECORD_VERSION),
    }
    for k, (got, want) in checks.items():
        if got != want:
            die(f"RMM {k}={got!r}, expected {want!r}")
    comps = {c.get("filepath"): c for c in r.get("components", []) if c.get("filepath")}
    for row in read_tsv(Path(a.archives)):
        c = comps.get(row["archive"])
        if c is None:
            die(f"{row['archive']} missing from RMM components")
        if int(c.get("size", -1)) != int(row["size_bytes"]):
            die(f"{row['archive']} RMM size {c.get('size')} != pinned {row['size_bytes']}")
        h = (c.get("checksum") or {}).get("hash", "")
        if h.lower() != row["sha256"].lower():
            die(f"{row['archive']} RMM sha256 {h} != pinned {row['sha256']}")
    print(f"record ok id={r['@id']} version={r['version']} license={r['license']} "
          f"modified={r.get('modified')} archives={len(read_tsv(Path(a.archives)))}")


def cmd_check_sha256(a) -> None:
    txt = Path(a.file).read_text(encoding="ascii", errors="replace").strip()
    tok = txt.split()[0].lower() if txt else ""
    if tok != a.expect.lower():
        die(f"{a.file}: published sha256 {tok!r} != pinned {a.expect}")
    print(f"sha256 file ok {Path(a.file).name}")


# ---------------------------------------------------------------- ranges
def parse_headers(path: Path) -> tuple[int, int, int, int]:
    """Return (status, start, end, total) of the LAST response in a curl -D dump."""
    blocks = re.split(r"\r?\n\r?\n", path.read_text(encoding="latin-1").strip())
    status = None
    crange = None
    for blk in blocks:
        lines = blk.splitlines()
        if not lines or not lines[0].startswith("HTTP/"):
            continue
        st = int(lines[0].split()[1])
        if st == 200 and "Connection established" in lines[0]:
            continue
        status, crange = st, None
        for ln in lines[1:]:
            if ln.lower().startswith("content-range:"):
                crange = ln.split(":", 1)[1].strip()
    if status != 206 or not crange:
        die(f"{path}: expected HTTP 206 with Content-Range, got status={status} range={crange}")
    m = re.match(r"bytes (\d+)-(\d+)/(\d+)$", crange)
    if not m:
        die(f"{path}: malformed Content-Range {crange!r}")
    return status, int(m.group(1)), int(m.group(2)), int(m.group(3))


def check_range(headers: Path, file: Path, start: int, end: int, total: int) -> bytes:
    _, s, e, t = parse_headers(headers)
    if (s, e, t) != (start, end, total):
        die(f"{headers}: Content-Range {s}-{e}/{t} != requested {start}-{end}/{total}")
    data = file.read_bytes()
    if len(data) != end - start + 1:
        die(f"{file}: {len(data)} bytes, expected {end - start + 1}")
    return data


def cmd_check_range(a) -> None:
    check_range(Path(a.headers), Path(a.file), a.start, a.end, a.total)
    print(f"range ok {Path(a.file).name} {a.start}-{a.end}/{a.total}")


def parse_eocd(tail: bytes, base: int) -> tuple[int, int, int]:
    i = tail.rfind(EOCD_SIG)
    if i < 0 or len(tail) - i < 22:
        die("EOCD signature not found in tail")
    _sig, dn, dcd, nd, nt, cds, cdo, clen = struct.unpack("<IHHHHIIH", tail[i:i + 22])
    if i + 22 + clen != len(tail):
        die(f"EOCD comment length {clen} does not reach end of archive")
    if dn or dcd or nd != nt:
        die("multi-disk archive")
    if 0xFFFF in (nd, nt) or 0xFFFFFFFF in (cds, cdo) or tail.rfind(ZIP64_LOCATOR_SIG) >= 0:
        die("archive needs ZIP64; this recipe refuses ZIP64 archives")
    if cdo + cds != base + i:
        die(f"central directory end {cdo + cds} != EOCD offset {base + i}")
    return cdo, cds, nt


def cmd_locate(a) -> None:
    _, s, e, t = parse_headers(Path(a.headers))
    tail = Path(a.tail).read_bytes()
    if t != a.size or e != a.size - 1 or len(tail) != e - s + 1:
        die(f"tail range {s}-{e}/{t} inconsistent with archive size {a.size}")
    cdo, cds, _nt = parse_eocd(tail, s)
    print(f"{cdo}\t{cdo + cds - 1}")


def parse_cd(cd: bytes, expected_entries: int) -> list[dict]:
    out = []
    p = 0
    while p < len(cd):
        if p + 46 > len(cd):
            die("truncated central directory entry")
        (sig, _vm, _vn, flag, meth, _mt, _md, crc, cs, us, fl, el, cl,
         _ds, _ia, _ea, lho) = CDH.unpack_from(cd, p)
        if sig != 0x02014B50:
            die(f"bad central directory signature at {p}")
        name = cd[p + 46:p + 46 + fl].decode("utf-8")
        out.append({"name": name, "flag": flag, "method": meth, "crc32": crc,
                    "csize": cs, "usize": us, "lho": lho, "fnlen": fl})
        p += 46 + fl + el + cl
    if len(out) != expected_entries:
        die(f"central directory has {len(out)} entries, EOCD says {expected_entries}")
    return out


def load_archive_cd(meta_dir: Path, archive: str, size: int) -> tuple[list[dict], int, int, str]:
    tail = meta_dir / f"{archive}.tail.bin"
    _, s, _e, _t = parse_headers(meta_dir / f"{archive}.tail.headers")
    cdo, cds, nt = parse_eocd(tail.read_bytes(), s)
    cd = check_range(meta_dir / f"{archive}.cd.headers", meta_dir / f"{archive}.cd.bin",
                     cdo, cdo + cds - 1, size)
    return parse_cd(cd, nt), cdo, cds, hashlib.sha256(cd).hexdigest()


# ---------------------------------------------------------------- derive
def cmd_derive(a) -> None:
    meta = Path(a.meta_dir)
    archives = read_tsv(Path(a.inventory))
    arch_rows, sel_rows, roster = [], [], []
    for row in archives:
        name, size = row["archive"], int(row["size_bytes"])
        ents, cdo, cds, cdsha = load_archive_cd(meta, name, size)
        arch_rows.append({"archive": name, "size_bytes": size, "sha256": row["sha256"],
                          "cd_offset": cdo, "cd_size": cds, "cd_entries": len(ents),
                          "cd_sha256": cdsha})
        offsets = sorted({e["lho"] for e in ents} | {cdo})
        nxt = {o: offsets[i + 1] for i, o in enumerate(offsets[:-1])}
        bullets: dict[str, set] = {}
        for e in ents:
            m = BULLET_RE.match(e["name"])
            if m:
                bullets.setdefault(m.group(2), set()).add(m.group(3) + m.group(4))
        selected = {}
        for e in ents:
            m = SELECT_RE.match(e["name"])
            if not m:
                continue
            if m.group(1) + ".zip" != name:
                die(f"{e['name']} sits in {name}")
            if e["method"] != 8 or e["usize"] == 0:
                die(f"{e['name']}: method {e['method']} usize {e['usize']}")
            end = nxt[e["lho"]] - 1
            if end - e["lho"] + 1 < 30 + e["fnlen"] + e["csize"]:
                die(f"{e['name']}: member span shorter than header + compressed size")
            bullet = m.group(2)
            if bullet in selected:
                die(f"duplicate Evo1 member for {bullet}")
            selected[bullet] = {"group": m.group(1), "bullet": bullet, "member": e["name"],
                                "local_header_offset": e["lho"], "range_end": end,
                                "compressed_size": e["csize"], "uncompressed_size": e["usize"],
                                "crc32": f"{e['crc32']:08x}"}
        for b in sorted(bullets):
            kinds = bullets[b]
            if b in selected:
                status = "selected"
            elif any(k.startswith("Evo_Fragment") for k in kinds):
                status = "excluded_fragment_scan_only"
            elif any(k.startswith("Evo") for k in kinds):
                status = "excluded_no_evo1_land"
            else:
                status = "excluded_no_evofinder_scan"
            roster.append({"group": name[:-4], "bullet": b, "status": status,
                           "evo_members": ",".join(sorted(k for k in kinds if k.startswith("Evo"))) or "-"})
        sel_rows.extend(selected[b] for b in sorted(selected))
    write_tsv(Path(a.archives_out), ARCHIVE_HEADER, arch_rows)
    write_tsv(Path(a.selection_out), SELECTION_HEADER, sel_rows)
    write_tsv(Path(a.roster_out), ["group", "bullet", "status", "evo_members"], roster)
    print(f"derived archives={len(arch_rows)} bullets={len(roster)} selected={len(sel_rows)} "
          f"compressed_bytes={sum(int(r['range_end']) - int(r['local_header_offset']) + 1 for r in sel_rows)}")


def cmd_compare(a) -> None:
    for d, p in ((a.derived_archives, a.pinned_archives), (a.derived_selection, a.pinned_selection),
                 (a.derived_roster, a.pinned_roster)):
        if Path(d).read_text(encoding="utf-8") != Path(p).read_text(encoding="utf-8"):
            die(f"derived {d} differs from pinned {p}")
    print("derived tables equal the pinned tables")


# ---------------------------------------------------------------- extract
def inflate_member(raw: bytes, row: dict) -> bytes:
    sig, _ver, flag, meth, _mt, _md, _crc, _cs, _us, fl, el = LFH.unpack_from(raw, 0)
    if sig != 0x04034B50:
        die(f"{row['member']}: bad local header signature")
    name = raw[30:30 + fl].decode("utf-8")
    if name != row["member"] or meth != 8:
        die(f"{row['member']}: local header name {name!r} method {meth}")
    ds = 30 + fl + el
    cs = int(row["compressed_size"])
    body = raw[ds:ds + cs]
    if len(body) != cs:
        die(f"{row['member']}: truncated deflate body")
    d = zlib.decompressobj(-15)
    out = d.decompress(body) + d.flush()
    if not d.eof or d.unused_data:
        die(f"{row['member']}: deflate stream does not end exactly at compressed size")
    if len(out) != int(row["uncompressed_size"]):
        die(f"{row['member']}: inflated {len(out)} != {row['uncompressed_size']}")
    crc = f"{zlib.crc32(out) & 0xFFFFFFFF:08x}"
    if crc != row["crc32"]:
        die(f"{row['member']}: CRC-32 {crc} != {row['crc32']}")
    rest = raw[ds + cs:]
    if flag & 8:
        if rest[:4] == b"PK\x07\x08":
            rest = rest[4:]
        dcrc, dcs, dus = struct.unpack_from("<III", rest, 0)
        if (f"{dcrc:08x}", dcs, dus) != (row["crc32"], cs, int(row["uncompressed_size"])):
            die(f"{row['member']}: data descriptor disagrees with central directory")
    return out


def cmd_extract(a) -> None:
    rows = {r["member"]: r for r in read_tsv(Path(a.selection))}
    row = rows.get(a.member) or die(f"{a.member} not in selection")
    start, end = int(row["local_header_offset"]), int(row["range_end"])
    raw = check_range(Path(a.headers), Path(a.range_file), start, end, a.total)
    blob = inflate_member(raw, row)
    info = x3p.validate_x3p(blob, a.member)
    out = Path(a.out)
    tmp = out.with_suffix(".x3p.part")
    tmp.write_bytes(blob)
    tmp.replace(out)
    print(f"extracted {out.name} {info['size_x']}x{info['size_y']} nan={info['nan_count']}")


def cmd_final_check(a) -> None:
    rows = read_tsv(Path(a.selection))
    want = {f"{r['bullet']}_Evo1.x3p": r for r in rows}
    xdir = Path(a.x3p_dir)
    bad = 0
    for f in sorted(xdir.glob("*.x3p")):
        r = want.get(f.name)
        if r is None:
            if a.prune:
                print(f"prune unpinned {f.name}")
                f.unlink()
                continue
            die(f"unpinned file {f}")
        blob = f.read_bytes()
        ok = (len(blob) == int(r["uncompressed_size"])
              and f"{zlib.crc32(blob) & 0xFFFFFFFF:08x}" == r["crc32"])
        if not ok:
            if a.prune:
                print(f"prune invalid {f.name}")
                f.unlink()
                bad += 1
                continue
            die(f"{f}: size/CRC mismatch")
        if not a.prune:
            x3p.validate_x3p(blob, f.name)
    if not a.prune:
        missing = [n for n in want if not (xdir / n).is_file()]
        if missing:
            die(f"{len(missing)} selected members missing, e.g. {missing[:3]}")
        print(f"final-check ok members={len(want)}")
    else:
        print(f"prune done invalid_removed={bad}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    p = sp.add_parser("check-record"); p.add_argument("--record", required=True); p.add_argument("--archives", required=True)
    p.set_defaults(fn=cmd_check_record)
    p = sp.add_parser("check-sha256"); p.add_argument("--file", required=True); p.add_argument("--expect", required=True)
    p.set_defaults(fn=cmd_check_sha256)
    p = sp.add_parser("locate"); p.add_argument("--tail", required=True); p.add_argument("--headers", required=True)
    p.add_argument("--size", type=int, required=True); p.set_defaults(fn=cmd_locate)
    p = sp.add_parser("check-range")
    for k in ("headers", "file"):
        p.add_argument(f"--{k}", required=True)
    for k in ("start", "end", "total"):
        p.add_argument(f"--{k}", type=int, required=True)
    p.set_defaults(fn=cmd_check_range)
    p = sp.add_parser("derive")
    for k in ("meta-dir", "inventory", "archives-out", "selection-out", "roster-out"):
        p.add_argument(f"--{k}", required=True)
    p.set_defaults(fn=cmd_derive)
    p = sp.add_parser("compare")
    for k in ("derived-archives", "pinned-archives", "derived-selection", "pinned-selection",
              "derived-roster", "pinned-roster"):
        p.add_argument(f"--{k}", required=True)
    p.set_defaults(fn=cmd_compare)
    p = sp.add_parser("extract")
    for k in ("selection", "member", "headers", "range-file", "out"):
        p.add_argument(f"--{k}", required=True)
    p.add_argument("--total", type=int, required=True); p.set_defaults(fn=cmd_extract)
    p = sp.add_parser("final-check"); p.add_argument("--selection", required=True); p.add_argument("--x3p-dir", required=True)
    p.add_argument("--prune", action="store_true"); p.set_defaults(fn=cmd_final_check)
    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
