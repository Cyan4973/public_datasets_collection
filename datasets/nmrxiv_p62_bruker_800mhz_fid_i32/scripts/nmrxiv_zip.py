#!/usr/bin/env python3
"""Range-access helpers for the nmrXiv P62 project ZIP and Bruker acqus files.

Pure standard library. Network I/O is done by curl in download.sh; this module
only parses bytes that curl already fetched:

  eocd     parse the archive tail, print central-directory offset/size/count
  plan     parse the central directory, write a TSV of every member with its
           exact local byte range [start, end] (start = local header offset,
           end = next local header offset - 1, or CD offset - 1 for the last),
           and a TSV of the acqus of every 1-D experiment (a fid with a
           sibling acqus and no acqu2s/ser)
  extract  validate one fetched member range (local header, name, DEFLATE
           stream, data descriptor, CRC32, sizes) and write the inflated member
  select   classify every 1-D experiment from its parsed acqus and write the
           selected fid members with their series id and sample name
  selftest synthetic ZIPs (stdlib zipfile), acqus parsing, classification and
           sample naming
"""
from __future__ import annotations

import argparse
import io
import re
import struct
import zlib
from pathlib import Path

EOCD_SIG = b"PK\x05\x06"
CD_SIG = b"PK\x01\x02"
LOCAL_SIG = b"PK\x03\x04"
DD_SIG = b"PK\x07\x08"
ZIP64_LOCATOR_SIG = b"PK\x06\x07"

# Acquisition invariants shared by both series (values as written in acqus).
COMMON_RULE = {
    "DTYPA": "0",  # int32 fid
    "BYTORDA": "0",  # little-endian
    "PARMODE": "0",  # 1-D
    "INSTRUM": "<spect>",
    "DSPFVS": "21",
    "DIGMOD": "3",
    "AQ_mod": "3",
    "GRPDLY": "76",
    "TOPSPIN": "3.2.b.71",
}
SOLVENT = "<CDCl3>"  # CD3CN runs (3 compounds) are excluded by rule
# (NUC1, PULPROG) -> series and its per-series invariants.
SERIES_RULES = {
    ("<1H>", "<zg30>"): (
        "bruker800_1h_zg30_fid_i32",
        {"TD": "65536", "NS": "32", "DECIM": "1248", "SW_h": "16025.641025641"},
        (800.0, 801.0),
    ),
    ("<13C>", "<zgzrse>"): (
        "bruker800_13c_zgzrse_fid_i32",
        {"TD": "102400", "DECIM": "400", "SW_h": "50000"},
        (201.0, 202.0),
    ),
}
SERIES_IDS = sorted(v[0] for v in SERIES_RULES.values())


def parse_eocd(tail: bytes, tail_offset: int, archive_size: int) -> dict:
    pos = tail.rfind(EOCD_SIG)
    if pos < 0 or pos + 22 > len(tail):
        raise ValueError("no end-of-central-directory record in archive tail")
    _, disk, cd_disk, n_disk, n_total, cd_size, cd_offset, comment_len = struct.unpack_from("<4s4H2IH", tail, pos)
    if tail_offset + pos + 22 + comment_len != archive_size:
        raise ValueError("EOCD comment length does not reach the end of the archive")
    if tail.rfind(ZIP64_LOCATOR_SIG, 0, pos) >= 0 or 0xFFFFFFFF in (cd_size, cd_offset) or n_total == 0xFFFF:
        raise ValueError("ZIP64 archive; this parser handles classic ZIP only")
    if disk != 0 or cd_disk != 0 or n_disk != n_total:
        raise ValueError("multi-disk archive")
    if cd_offset + cd_size != tail_offset + pos:
        raise ValueError("central directory does not end at the EOCD record")
    return {"cd_offset": cd_offset, "cd_size": cd_size, "entries": n_total}


def parse_cd(cd: bytes) -> list[dict]:
    entries = []
    pos = 0
    while pos < len(cd):
        if cd[pos : pos + 4] != CD_SIG:
            raise ValueError(f"bad central-directory signature at {pos}")
        f = struct.unpack_from("<4s6H3I5H2I", cd, pos)
        flags, method, crc, csize, usize = f[3], f[4], f[7], f[8], f[9]
        name_len, extra_len, comment_len, local_offset = f[10], f[11], f[12], f[16]
        raw_name = cd[pos + 46 : pos + 46 + name_len]
        name = raw_name.decode("utf-8" if flags & 0x800 else "cp437")
        if 0xFFFFFFFF in (csize, usize, local_offset):
            raise ValueError(f"ZIP64 member {name!r}")
        if "\t" in name or "\n" in name or "\r" in name:
            raise ValueError(f"member name with control characters {name!r}")
        entries.append(
            {"name": name, "flags": flags, "method": method, "crc32": crc, "csize": csize, "usize": usize, "offset": local_offset}
        )
        pos += 46 + name_len + extra_len + comment_len
    if pos != len(cd):
        raise ValueError("central directory overruns its declared size")
    return entries


def assign_ranges(entries: list[dict], cd_offset: int) -> None:
    ordered = sorted(entries, key=lambda e: e["offset"])
    for i, entry in enumerate(ordered):
        nxt = ordered[i + 1]["offset"] if i + 1 < len(ordered) else cd_offset
        if nxt <= entry["offset"]:
            raise ValueError(f"overlapping local headers at {entry['offset']}")
        entry["start"] = entry["offset"]
        entry["end"] = nxt - 1
        if entry["end"] - entry["start"] + 1 < 30 + entry["csize"]:
            raise ValueError(f"member {entry['name']!r} range shorter than its compressed size")


def extract_member(payload: bytes, entry: dict) -> bytes:
    """Validate a local record (header + data [+ descriptor]) against the CD entry."""
    if payload[:4] != LOCAL_SIG:
        raise ValueError("range does not start with a local file header")
    f = struct.unpack_from("<4s5H3I2H", payload, 0)
    flags, method, crc, csize, usize, name_len, extra_len = f[2], f[3], f[6], f[7], f[8], f[9], f[10]
    name = payload[30 : 30 + name_len].decode("utf-8" if flags & 0x800 else "cp437")
    if name != entry["name"]:
        raise ValueError(f"local name {name!r} != CD name {entry['name']!r}")
    if method != entry["method"] or flags != entry["flags"]:
        raise ValueError("local method/flags differ from the central directory")
    if not flags & 0x08 and (crc, csize, usize) != (entry["crc32"], entry["csize"], entry["usize"]):
        raise ValueError("local header sizes/CRC differ from the central directory")
    data_start = 30 + name_len + extra_len  # local extra length may differ from the CD one
    data_end = data_start + entry["csize"]
    if data_end > len(payload):
        raise ValueError("member range truncated")
    data = payload[data_start:data_end]
    if method == 8:
        dec = zlib.decompressobj(-zlib.MAX_WBITS)
        out = dec.decompress(data) + dec.flush()
        if not dec.eof or dec.unused_data:
            raise ValueError("DEFLATE stream does not end exactly at the compressed size")
    elif method == 0:
        out = data
    else:
        raise ValueError(f"unsupported compression method {method}")
    if len(out) != entry["usize"]:
        raise ValueError(f"inflated size {len(out)} != {entry['usize']}")
    actual_crc = zlib.crc32(out) & 0xFFFFFFFF
    if actual_crc != entry["crc32"]:
        raise ValueError(f"CRC32 {actual_crc:08x} != CD {entry['crc32']:08x}")
    trailer = payload[data_end:]
    if flags & 0x08:
        body = trailer[4:] if trailer[:4] == DD_SIG else trailer
        if len(body) not in (12, 20):
            raise ValueError(f"unexpected data-descriptor length {len(trailer)}")
        dd_crc = struct.unpack_from("<I", body, 0)[0]
        if len(body) == 12:
            dd_c, dd_u = struct.unpack_from("<2I", body, 4)
        else:
            dd_c, dd_u = struct.unpack_from("<2Q", body, 4)
        if (dd_crc, dd_c, dd_u) != (entry["crc32"], entry["csize"], entry["usize"]):
            raise ValueError("data descriptor disagrees with the central directory")
    elif trailer:
        raise ValueError(f"{len(trailer)} unexpected bytes after member data")
    return out


# ---------------------------------------------------------------- acqus

JCAMP_PARAM = re.compile(r"^##\$([A-Za-z0-9_]+)=\s*(.*)$")


def parse_acqus(text: str) -> dict:
    """Single-line ##$KEY= value parameters plus the TopSpin version from ##TITLE."""
    params: dict[str, str] = {}
    lines = text.splitlines()
    for line in lines:
        m = JCAMP_PARAM.match(line)
        if m:
            params[m.group(1)] = m.group(2).strip()
    title = next((l for l in lines if l.startswith("##TITLE=")), "")
    m = re.search(r"TOPSPIN\s+Version\s+(\S+)", title, flags=re.I)
    params["TOPSPIN"] = m.group(1) if m else ""
    return params


def classify(params: dict, where: str = "") -> tuple[str | None, str]:
    """Return (series_id, reason); None = excluded by rule. Raises when an
    experiment of a selected kind violates an acquisition invariant."""
    key = (params.get("NUC1"), params.get("PULPROG"))
    if key not in SERIES_RULES:
        return None, f"pulprog {key[1]} nuc {key[0]}"
    if params.get("SOLVENT") != SOLVENT:
        return None, f"solvent {params.get('SOLVENT')}"
    series, rule, (bf_lo, bf_hi) = SERIES_RULES[key]
    for k, want in list(COMMON_RULE.items()) + list(rule.items()):
        if params.get(k) != want:
            raise ValueError(f"{where}: {series} invariant {k}={params.get(k)!r}, want {want!r}")
    bf1 = float(params["BF1"])
    if not bf_lo <= bf1 < bf_hi:
        raise ValueError(f"{where}: BF1 {bf1} outside [{bf_lo}, {bf_hi})")
    return series, "selected"


# ---------------------------------------------------------------- paths / TSV

SAFE_COMPONENT = re.compile(r"[A-Za-z0-9._+()-][A-Za-z0-9._+() -]*")


def member_dir(name: str) -> str:
    return name.rsplit("/", 1)[0]


def local_relpath(name: str) -> str:
    """Archive member name -> path below downloads/<id>/members/ (drop the UUID root)."""
    parts = [p for p in name.split("/") if p]
    if len(parts) < 3:
        raise ValueError(f"unexpected member path {name!r}")
    for p in parts:
        if p in (".", "..") or not SAFE_COMPONENT.fullmatch(p):
            raise ValueError(f"unsafe member path component {p!r}")
    return "/".join(parts[1:])


def sample_name(fid_name: str) -> str:
    """'.../data/YAC_1B (Compound 6)/11/fid' -> 'C06_YAC_1B__11'.

    Works for the three folder styles in P62: 'Compound_2_YAC_1F',
    'YAC_1B (Compound 6)' and 'Compound_5_YAC_4K_NMReDATA_MNova_OrigFIDs/Compound_5_YAC_4K'."""
    rel = local_relpath(fid_name)
    parts = rel.split("/")
    if parts[-1] != "fid" or not parts[-2].isdigit():
        raise ValueError(f"unexpected fid path {rel!r}")
    folder = "/".join(parts[:-2])
    nums = set(re.findall(r"Compound[_ ](\d+)", folder))
    codes = set(re.findall(r"YAC_([0-9][A-Z])(?![A-Za-z0-9])", folder))
    if len(nums) != 1 or len(codes) != 1:
        raise ValueError(f"cannot derive compound/YAC code from {folder!r}")
    return f"C{int(nums.pop()):02d}_YAC_{codes.pop()}__{parts[-2]}"


PLAN_COLUMNS = ["name", "flags", "method", "crc32", "csize", "usize", "offset", "start", "end"]


def read_tsv(path: Path) -> list[dict]:
    lines = path.read_text(encoding="utf-8").splitlines()
    head = lines[0].split("\t")
    rows = []
    for line in lines[1:]:
        row = dict(zip(head, line.split("\t")))
        for key in ("flags", "method", "crc32", "csize", "usize", "offset", "start", "end"):
            if key in row:
                row[key] = int(row[key], 16) if key == "crc32" else int(row[key])
        rows.append(row)
    return rows


def write_plan(entries: list[dict], path: Path, extra: list[str] | None = None) -> None:
    extra = extra or []
    with path.open("w", encoding="utf-8") as fh:
        fh.write("\t".join(PLAN_COLUMNS + extra) + "\n")
        for e in entries:
            vals = [e["name"], e["flags"], e["method"], f"{e['crc32']:08x}", e["csize"], e["usize"], e["offset"], e["start"], e["end"]]
            vals += [e[k] for k in extra]
            fh.write("\t".join(str(v) for v in vals) + "\n")


def one_d_acqus(by_name: dict[str, dict]) -> tuple[list[dict], int]:
    fid_dirs = sorted(member_dir(n) for n in by_name if n.endswith("/fid"))
    rows, excluded = [], 0
    for d in fid_dirs:
        if f"{d}/acqus" not in by_name or f"{d}/acqu2s" in by_name or f"{d}/ser" in by_name:
            excluded += 1
            continue
        rows.append(by_name[f"{d}/acqus"])
    return rows, excluded


# ---------------------------------------------------------------- commands


def cmd_eocd(args: argparse.Namespace) -> None:
    tail = Path(args.tail).read_bytes()
    info = parse_eocd(tail, args.archive_size - len(tail), args.archive_size)
    print(f"{info['cd_offset']} {info['cd_size']} {info['entries']}")


def cmd_plan(args: argparse.Namespace) -> None:
    cd = Path(args.cd).read_bytes()
    entries = parse_cd(cd)
    if len(entries) != args.entries:
        raise SystemExit(f"CD entry count {len(entries)} != EOCD {args.entries}")
    assign_ranges(entries, args.cd_offset)
    by_name = {e["name"]: e for e in entries}
    if len(by_name) != len(entries):
        raise SystemExit("duplicate member names")
    write_plan(entries, Path(args.all_out))
    rows, excluded = one_d_acqus(by_name)
    for r in rows:
        local_relpath(r["name"])
    write_plan(rows, Path(args.acqus_out))
    print(f"plan entries={len(entries)} acqus_candidates={len(rows)} excluded_non1d={excluded}")
    if args.expect is not None and len(rows) != args.expect:
        raise SystemExit(f"{len(rows)} 1-D acqus candidates, expected {args.expect}")


def cmd_extract(args: argparse.Namespace) -> None:
    rows = [r for r in read_tsv(Path(args.plan)) if r["name"] == args.name]
    if len(rows) != 1:
        raise SystemExit(f"member {args.name!r} not in plan")
    entry = rows[0]
    payload = Path(args.range_file).read_bytes()
    if len(payload) != entry["end"] - entry["start"] + 1:
        raise SystemExit(f"range length {len(payload)} != planned {entry['end'] - entry['start'] + 1}")
    out = extract_member(payload, entry)
    dest = Path(args.out)
    tmp = dest.with_name(dest.name + ".part")
    tmp.write_bytes(out)
    tmp.replace(dest)


def select(members: Path, acqus_rows: list[dict], all_rows: dict[str, dict]) -> tuple[list[dict], dict[str, int]]:
    tally: dict[str, int] = {}
    selected = []
    for row in acqus_rows:
        params = parse_acqus((members / local_relpath(row["name"])).read_text(encoding="latin-1"))
        series, reason = classify(params, row["name"])
        tally[f"{series or 'excluded'}: {reason}"] = tally.get(f"{series or 'excluded'}: {reason}", 0) + 1
        if series is None:
            continue
        fid = dict(all_rows[member_dir(row["name"]) + "/fid"])
        if fid["usize"] != 4 * int(params["TD"]):
            raise ValueError(f"{fid['name']}: size {fid['usize']} != 4*TD ({params['TD']})")
        fid["series"] = series
        fid["sample"] = sample_name(fid["name"])
        selected.append(fid)
    selected.sort(key=lambda e: (e["series"], e["sample"]))
    if len({e["sample"] for e in selected}) != len(selected):
        raise ValueError("sample names are not unique")
    if len({e["crc32"] for e in selected}) != len(selected):
        raise ValueError("duplicate fid CRC32 among the selected members (copied experiment)")
    for s in SERIES_IDS:
        compounds = [e["sample"].split("__")[0] for e in selected if e["series"] == s]
        if len(set(compounds)) != len(compounds):
            raise ValueError(f"{s}: a compound contributes more than one fid")
    return selected, tally


def cmd_select(args: argparse.Namespace) -> None:
    all_rows = {r["name"]: r for r in read_tsv(Path(args.all_plan))}
    selected, tally = select(Path(args.members_dir), read_tsv(Path(args.acqus_plan)), all_rows)
    for key in sorted(tally):
        print(f"acqus_tally {tally[key]:4d}  {key}")
    write_plan(selected, Path(args.out), extra=["series", "sample"])
    per = {s: sum(e["series"] == s for e in selected) for s in SERIES_IDS}
    print(f"selected_fids={len(selected)} per_series={per}")
    if args.expect is not None and len(selected) != args.expect:
        raise SystemExit(f"selected {len(selected)} fids, expected {args.expect}")


def cmd_selftest(_: argparse.Namespace) -> None:
    import random
    import zipfile

    class Unseekable(io.RawIOBase):
        def __init__(self) -> None:
            self.buf = bytearray()

        def writable(self) -> bool:
            return True

        def write(self, b) -> int:
            self.buf += b
            return len(b)

    rng = random.Random(7)
    members = {
        "uuid//data/YAC_1B (Compound 6)/11/acqus": b"##TITLE= Parameter file, TOPSPIN\t\tVersion 3.2.b.71\n##$DTYPA= 0\n",
        "uuid//data/YAC_1B (Compound 6)/11/fid": struct.pack("<512i", *[rng.randint(-(2**31), 2**31 - 1) for _ in range(512)]),
        "uuid//data/YAC_1B (Compound 6)/11/pdata/1/1r": bytes(rng.getrandbits(8) for _ in range(3000)),
        "uuid//data/Compound_2_YAC_1F/12/stored.txt": b"stored member\n" * 10,
    }
    for mode in ("seekable", "streamed"):
        sink = io.BytesIO() if mode == "seekable" else Unseekable()
        with zipfile.ZipFile(sink, "w") as zf:
            for name, data in members.items():
                info = zipfile.ZipInfo(name)
                info.compress_type = zipfile.ZIP_STORED if name.endswith(".txt") else zipfile.ZIP_DEFLATED
                if name.endswith("1r"):
                    info.extra = struct.pack("<HH4s", 0xCAFE, 4, b"abcd")
                zf.writestr(info, data)
        blob = bytes(sink.getvalue() if mode == "seekable" else sink.buf)
        tail = blob[-100:]
        info = parse_eocd(tail, len(blob) - len(tail), len(blob))
        entries = parse_cd(blob[info["cd_offset"] : info["cd_offset"] + info["cd_size"]])
        assert len(entries) == info["entries"] == len(members)
        assign_ranges(entries, info["cd_offset"])
        for e in entries:
            assert extract_member(blob[e["start"] : e["end"] + 1], e) == members[e["name"]], e["name"]
            if mode == "streamed" and e["method"] == 8:
                assert e["flags"] & 0x08, "expected a data descriptor in streamed mode"
        by_name = {e["name"]: e for e in entries}
        rows, excluded = one_d_acqus(by_name)
        assert [r["name"] for r in rows] == ["uuid//data/YAC_1B (Compound 6)/11/acqus"] and excluded == 0
        e = by_name["uuid//data/YAC_1B (Compound 6)/11/fid"]
        rec = blob[e["start"] : e["end"] + 1]
        nl, el = struct.unpack_from("<2H", rec, 26)
        pad = struct.pack("<HH8s", 0xBEEF, 8, b"12345678")
        grown = rec[:26] + struct.pack("<2H", nl, el + len(pad)) + rec[30 : 30 + nl + el] + pad + rec[30 + nl + el :]
        assert extract_member(grown, e) == members[e["name"]]
        bad = bytearray(rec)
        bad[80] ^= 0xFF
        for broken in (bytes(bad), rec[:-1]):
            try:
                extract_member(broken, e)
            except (ValueError, zlib.error, struct.error):
                pass
            else:
                raise AssertionError("corrupted/truncated member accepted")
    base = (
        "##TITLE= Parameter file, TOPSPIN\t\tVersion 3.2.b.71\n##ORIGIN= Bruker BioSpin GmbH\n"
        "##$DTYPA= 0\n##$BYTORDA= 0\n##$PARMODE= 0\n##$INSTRUM= <spect>\n##$DSPFVS= 21\n##$DIGMOD= 3\n"
        "##$AQ_mod= 3\n##$GRPDLY= 76\n##$SOLVENT= <CDCl3>\n"
    )
    h = parse_acqus(base + "##$NUC1= <1H>\n##$PULPROG= <zg30>\n##$TD= 65536\n##$NS= 32\n##$DECIM= 1248\n##$SW_h= 16025.641025641\n##$BF1= 800.066\n")
    assert h["TOPSPIN"] == "3.2.b.71"
    assert classify(h) == ("bruker800_1h_zg30_fid_i32", "selected")
    c = parse_acqus(base + "##$NUC1= <13C>\n##$PULPROG= <zgzrse>\n##$TD= 102400\n##$NS= 2048\n##$DECIM= 400\n##$SW_h= 50000\n##$BF1= 201.176755713\n")
    assert classify(c) == ("bruker800_13c_zgzrse_fid_i32", "selected")
    assert classify(dict(h, SOLVENT="<CD3CN>"))[0] is None
    assert classify(dict(h, PULPROG="<pulsecal.2>"))[0] is None
    for broken in (dict(h, DTYPA="2"), dict(h, BYTORDA="1"), dict(c, TD="4096"), dict(h, TOPSPIN="4.0.5"), dict(h, BF1="600.13")):
        try:
            classify(broken)
        except ValueError:
            pass
        else:
            raise AssertionError("invariant violation accepted")
    assert sample_name("u//data/YAC_1B (Compound 6)/20/fid") == "C06_YAC_1B__20"
    assert sample_name("u//data/Compound_2_YAC_1F/11/fid") == "C02_YAC_1F__11"
    assert sample_name("u//data/Compound_5_YAC_4K_NMReDATA_MNova_OrigFIDs/Compound_5_YAC_4K/12/fid") == "C05_YAC_4K__12"
    assert sample_name("u//data/Compound_1_YAC_1I_NMReDATA_MNova_OrigFIDs/30/fid") == "C01_YAC_1I__30"
    for bad_path in ("u//data/../x/11/fid", "u//data/a;b/11/fid"):
        try:
            local_relpath(bad_path)
        except ValueError:
            pass
        else:
            raise AssertionError("unsafe path accepted")
    print("selftest ok (seekable + data-descriptor ZIPs, stored/deflated, local extra, corruption, acqus rule, naming)")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("eocd")
    p.add_argument("--tail", required=True)
    p.add_argument("--archive-size", type=int, required=True)
    p = sub.add_parser("plan")
    p.add_argument("--cd", required=True)
    p.add_argument("--cd-offset", type=int, required=True)
    p.add_argument("--entries", type=int, required=True)
    p.add_argument("--all-out", required=True)
    p.add_argument("--acqus-out", required=True)
    p.add_argument("--expect", type=int)
    p = sub.add_parser("extract")
    p.add_argument("--plan", required=True)
    p.add_argument("--name", required=True)
    p.add_argument("--range-file", required=True)
    p.add_argument("--out", required=True)
    p = sub.add_parser("select")
    p.add_argument("--members-dir", required=True)
    p.add_argument("--acqus-plan", required=True)
    p.add_argument("--all-plan", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--expect", type=int)
    sub.add_parser("selftest")
    args = ap.parse_args()
    {"eocd": cmd_eocd, "plan": cmd_plan, "extract": cmd_extract, "select": cmd_select, "selftest": cmd_selftest}[args.cmd](args)


if __name__ == "__main__":
    main()
