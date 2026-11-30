#!/usr/bin/env python3
"""Range-access helpers for the nmrXiv P156 project ZIP and Bruker 2-D parameter files.

Pure standard library. Network I/O is done by curl in download.sh; this module
only parses bytes that curl already fetched:

  eocd     parse the archive tail, print central-directory offset/size/count
  plan     parse the central directory, write a TSV of every member with its
           exact local byte range [start, end] (start = local header offset,
           end = next local header offset - 1, or CD offset - 1 for the last),
           and a TSV of the parameter files (acqus, acqu2s, pdata/1/procs,
           pdata/1/proc2s) of every experiment that has a pdata/1/2rr
  extract  validate one fetched member range (local header, name, DEFLATE
           stream, data descriptor, CRC32, sizes) and write the inflated member
  select   classify every 2rr from its parsed parameter files and write the
           selected 2rr members with their series id
  selftest synthetic ZIPs (stdlib zipfile), JCAMP parsing, classification and
           Bruker submatrix de-tiling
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

RR_PATTERN = re.compile(r"^[^/]+//[^/]+/[^/]+/pdata/1/2rr$")

# Pulse program -> primary series. Everything else is excluded (DIPSI TOCSY,
# DQF-COSY cosydfph, non-edited hsqcgpph, hmqcgpqf, ROESY).
SERIES_BY_PULPROG = {
    "<cosygpppqf>": "cosy_magnitude_2rr_i32",
    "<hmbcgpl2ndqf>": "hmbc_magnitude_2rr_i32",
    "<hmbcgplpndqf>": "hmbc_magnitude_2rr_i32",
    "<hsqcetgpsi2>": "hsqc_edited_phase_2rr_i32",
    "<noesygpphpp>": "noesy_phase_2rr_i32",
    "<noesygpph>": "noesy_phase_2rr_i32",
}
# Processing invariants per series (F1 = proc2s). Violations are fatal: they
# would mean the archive or the rule's assumptions changed.
SERIES_F1_MC2 = {
    "cosy_magnitude_2rr_i32": {"0"},
    "hmbc_magnitude_2rr_i32": {"0"},
    "hsqc_edited_phase_2rr_i32": {"5"},
    "noesy_phase_2rr_i32": {"2", "4"},
}
SERIES_F1_PHMOD = {
    "cosy_magnitude_2rr_i32": {"2"},
    "hmbc_magnitude_2rr_i32": {"2"},
    "hsqc_edited_phase_2rr_i32": {"0", "1"},
    "noesy_phase_2rr_i32": {"0", "1"},
}
SERIES_IDS = sorted(set(SERIES_BY_PULPROG.values()))


def parse_eocd(tail: bytes, tail_offset: int, archive_size: int) -> dict:
    pos = tail.rfind(EOCD_SIG)
    if pos < 0 or pos + 22 > len(tail):
        raise ValueError("no end-of-central-directory record in archive tail")
    _, disk, cd_disk, n_disk, n_total, cd_size, cd_offset, comment_len = struct.unpack_from(
        "<4s4H2IH", tail, pos
    )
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
        if "\t" in name or "\n" in name:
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


# ---------------------------------------------------------------- JCAMP parameters

JCAMP_PARAM = re.compile(r"^##\$([A-Za-z0-9_]+)=\s*(.*)$")


def parse_jcamp(text: str) -> dict:
    """Single-line ##$KEY= value parameters (array continuation lines are ignored)."""
    params: dict[str, str] = {}
    for line in text.splitlines():
        m = JCAMP_PARAM.match(line)
        if m:
            params[m.group(1)] = m.group(2).strip()
    return params


def classify(acqus: dict, acqu2s: dict, procs: dict, proc2s: dict) -> tuple[str | None, str]:
    """Return (series_id, reason). series_id None means excluded by rule."""
    if acqus.get("PARMODE") != "1" or "TD" not in acqu2s:  # acqu2s carries no PARMODE
        return None, f"PARMODE={acqus.get('PARMODE')}"
    pp = acqus.get("PULPROG", "")
    series = SERIES_BY_PULPROG.get(pp)
    if series is None:
        return None, f"pulprog {pp}"
    if acqus.get("INSTRUM") != "<spect>" or not 400.0 <= float(acqus.get("BF1", "0")) < 401.0:
        return None, f"spectrometer {acqus.get('INSTRUM')} BF1={acqus.get('BF1')}"
    if acqus.get("NUC1") != "<1H>":
        return None, f"NUC1 {acqus.get('NUC1')}"
    return series, "selected"


def geometry(procs: dict, proc2s: dict, usize: int, where: str) -> dict:
    """Hard checks on a selected 2rr; returns its geometry. Raises on violation."""
    if procs.get("BYTORDP") != "0" or procs.get("DTYPP") != "0":
        raise ValueError(f"{where}: BYTORDP={procs.get('BYTORDP')} DTYPP={procs.get('DTYPP')} (need 0/0: LE int32)")
    si2, xd2 = int(procs["SI"]), int(procs["XDIM"])  # F2 (direct, fastest axis)
    si1, xd1 = int(proc2s["SI"]), int(proc2s["XDIM"])  # F1 (indirect)
    if xd2 != si2:
        raise ValueError(f"{where}: F2 XDIM {xd2} != SI {si2}; submatrix order would differ from row-major")
    if xd1 <= 0 or si1 % xd1:
        raise ValueError(f"{where}: F1 SI {si1} not a multiple of XDIM {xd1}")
    if usize != 4 * si1 * si2:
        raise ValueError(f"{where}: 2rr size {usize} != 4*{si1}*{si2}")
    return {"si_f2": si2, "xdim_f2": xd2, "si_f1": si1, "xdim_f1": xd1, "nc_proc": int(procs["NC_proc"])}


def check_processing(series: str, proc2s: dict, where: str) -> None:
    if proc2s.get("MC2") not in SERIES_F1_MC2[series] or proc2s.get("PH_mod") not in SERIES_F1_PHMOD[series]:
        raise ValueError(f"{where}: unexpected F1 MC2={proc2s.get('MC2')} PH_mod={proc2s.get('PH_mod')} for {series}")


def detile(values, si_f2: int, si_f1: int, xd_f2: int, xd_f1: int) -> list:
    """Bruker submatrix order -> row-major (rows = F1, columns = F2).

    The file is a sequence of (xd_f1 x xd_f2) submatrices, F2 blocks fastest,
    each stored row-major. When xd_f2 == si_f2 this is the identity.
    """
    out = [0] * (si_f1 * si_f2)
    nb2 = si_f2 // xd_f2
    k = 0
    for b1 in range(si_f1 // xd_f1):
        for b2 in range(nb2):
            for r in range(xd_f1):
                row = (b1 * xd_f1 + r) * si_f2 + b2 * xd_f2
                out[row : row + xd_f2] = values[k : k + xd_f2]
                k += xd_f2
    return out


# ---------------------------------------------------------------- paths / TSV


def member_dir(name: str) -> str:
    return name.rsplit("/", 1)[0]


def experiment_dir(rr_name: str) -> str:
    return rr_name[: -len("/pdata/1/2rr")]


def local_relpath(name: str) -> str:
    """Archive member name -> path below downloads/<id>/members/ (drop the UUID root)."""
    parts = [p for p in name.split("/") if p]
    if len(parts) < 3:
        raise ValueError(f"unexpected member path {name!r}")
    for p in parts:
        if p in (".", "..") or not re.fullmatch(r"[A-Za-z0-9._+-][A-Za-z0-9._+ -]*", p):
            raise ValueError(f"unsafe member path component {p!r}")
    return "/".join(parts[1:])


def sample_name(rr_name: str) -> str:
    rel = local_relpath(rr_name)
    compound, experiment = rel.split("/")[:2]
    return f"{compound}__{experiment}".replace(" ", "_")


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


def param_names(rr_name: str) -> dict[str, str]:
    exp = experiment_dir(rr_name)
    pd = member_dir(rr_name)
    return {"acqus": f"{exp}/acqus", "acqu2s": f"{exp}/acqu2s", "procs": f"{pd}/procs", "proc2s": f"{pd}/proc2s"}


def load_params(members: Path, rr_name: str) -> dict[str, dict]:
    return {k: parse_jcamp((members / local_relpath(v)).read_text(encoding="latin-1")) for k, v in param_names(rr_name).items()}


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
    rr = sorted(n for n in by_name if n.endswith("/2rr"))
    bad = [n for n in rr if not RR_PATTERN.match(n)]
    if bad:
        raise SystemExit(f"2rr members outside <compound>/<experiment>/pdata/1/: {bad[:3]}")
    params = []
    for n in rr:
        local_relpath(n)
        for leaf, pname in param_names(n).items():
            if pname not in by_name:
                raise SystemExit(f"{n}: missing parameter file {leaf}")
            params.append(by_name[pname])
    write_plan(params, Path(args.params_out))
    print(f"plan entries={len(entries)} rr_members={len(rr)} param_members={len(params)}")
    if args.expect_rr is not None and len(rr) != args.expect_rr:
        raise SystemExit(f"{len(rr)} 2rr members, expected {args.expect_rr}")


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


def cmd_select(args: argparse.Namespace) -> None:
    members = Path(args.members_dir)
    all_rows = {r["name"]: r for r in read_tsv(Path(args.all_plan))}
    rr = sorted(n for n in all_rows if n.endswith("/2rr"))
    tally: dict[str, int] = {}
    selected = []
    for n in rr:
        p = load_params(members, n)
        series, reason = classify(p["acqus"], p["acqu2s"], p["procs"], p["proc2s"])
        key = f"{reason} [{series}]" if series else f"excluded: {reason}"
        tally[key] = tally.get(key, 0) + 1
        if series is None:
            continue
        geometry(p["procs"], p["proc2s"], all_rows[n]["usize"], n)
        check_processing(series, p["proc2s"], n)
        selected.append(dict(all_rows[n], series=series))
    crcs = [e["crc32"] for e in selected]
    if len(set(crcs)) != len(crcs):
        raise SystemExit("duplicate 2rr payloads (same CRC32) among the selected members")
    for key in sorted(tally):
        print(f"select_tally {tally[key]:4d}  {key}")
    selected.sort(key=lambda e: (e["series"], e["name"]))
    write_plan(selected, Path(args.out), extra=["series"])
    counts = {s: sum(1 for e in selected if e["series"] == s) for s in SERIES_IDS}
    print(f"selected_rr={len(selected)} " + " ".join(f"{k}={v}" for k, v in counts.items()))
    if args.expect is not None and len(selected) != args.expect:
        raise SystemExit(f"selected {len(selected)} 2rr members, expected {args.expect}")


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
        "uuid//Compound 1/COSY/acqus": b"##TITLE= Parameter file\n##$PARMODE= 1\n",
        "uuid//Compound 1/COSY/pdata/1/2rr": struct.pack("<4096i", *[rng.randint(-2**31, 2**31 - 1) for _ in range(4096)]),
        "uuid//Compound 1/COSY/pdata/1/procs": bytes(rng.getrandbits(8) for _ in range(3000)),
        "uuid//Compound 2/HSQC d-acetone/stored.txt": b"stored member\n" * 10,
    }
    for mode in ("seekable", "streamed"):
        sink = io.BytesIO() if mode == "seekable" else Unseekable()
        with zipfile.ZipFile(sink, "w") as zf:
            for name, data in members.items():
                info = zipfile.ZipInfo(name)
                info.compress_type = zipfile.ZIP_STORED if name.endswith(".txt") else zipfile.ZIP_DEFLATED
                if name.endswith("procs"):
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
        e = next(x for x in entries if x["name"].endswith("/2rr"))
        rec = blob[e["start"] : e["end"] + 1]
        nl, el = struct.unpack_from("<2H", rec, 26)
        pad = struct.pack("<HH8s", 0xBEEF, 8, b"12345678")
        grown = rec[:26] + struct.pack("<2H", nl, el + len(pad)) + rec[30 : 30 + nl + el] + pad + rec[30 + nl + el :]
        assert extract_member(grown, e) == members[e["name"]]
        bad = bytearray(rec)
        bad[80] ^= 0xFF
        try:
            extract_member(bytes(bad), e)
        except (ValueError, zlib.error):
            pass
        else:
            raise AssertionError("corrupted member accepted")
        try:
            extract_member(rec[:-1], e)
        except ValueError:
            pass
        else:
            raise AssertionError("truncated member accepted")
    # parameters and classification
    acq = parse_jcamp("##TITLE= Parameter file, TOPSPIN\t\tVersion 3.5\n##$BF1= 400.17\n##$INSTRUM= <spect>\n"
                      "##$NUC1= <1H>\n##$PARMODE= 1\n##$PULPROG= <hsqcetgpsi2>\n##$P= (0..63)\n10 20 30\n")
    acq2 = {"TD": "256"}
    procs = parse_jcamp("##$BYTORDP= 0\n##$DTYPP= 0\n##$NC_proc= -10\n##$SI= 1024\n##$XDIM= 1024\n")
    proc2s = {"SI": "1024", "XDIM": "128", "MC2": "5", "PH_mod": "0"}
    assert classify(acq, acq2, procs, proc2s) == ("hsqc_edited_phase_2rr_i32", "selected")
    assert geometry(procs, proc2s, 4 * 1024 * 1024, "t")["nc_proc"] == -10
    check_processing("hsqc_edited_phase_2rr_i32", proc2s, "t")
    for mutate, exc in ((("procs", "DTYPP", "2"), ValueError), (("procs", "XDIM", "256"), ValueError), (("proc2s", "XDIM", "100"), ValueError)):
        d = {"procs": dict(procs), "proc2s": dict(proc2s)}
        d[mutate[0]][mutate[1]] = mutate[2]
        try:
            geometry(d["procs"], d["proc2s"], 4 * 1024 * 1024, "t")
        except exc:
            pass
        else:
            raise AssertionError(f"geometry accepted {mutate}")
    for key, val in (("PULPROG", "<dipsi2gpphzs>"), ("BF1", "500.13"), ("INSTRUM", "<Avance NEO 500>"), ("PARMODE", "0")):
        assert classify(dict(acq, **{key: val}), acq2, procs, proc2s)[0] is None, key
    try:
        check_processing("cosy_magnitude_2rr_i32", proc2s, "t")
    except ValueError:
        pass
    else:
        raise AssertionError("processing mismatch accepted")
    # de-tiling: identity when F2 XDIM == SI; correct reorder for a tiled matrix
    si2, si1 = 8, 6
    rowmajor = list(range(si1 * si2))
    assert detile(rowmajor, si2, si1, si2, 2) == rowmajor
    assert detile(rowmajor, si2, si1, si2, si1) == rowmajor
    xd2, xd1 = 4, 3
    tiled = []
    for b1 in range(si1 // xd1):
        for b2 in range(si2 // xd2):
            for r in range(xd1):
                for c in range(xd2):
                    tiled.append((b1 * xd1 + r) * si2 + b2 * xd2 + c)
    assert tiled != rowmajor and detile(tiled, si2, si1, xd2, xd1) == rowmajor
    assert local_relpath("uuid//Compound 45/COSY d-acetone/pdata/1/2rr") == "Compound 45/COSY d-acetone/pdata/1/2rr"
    assert sample_name("uuid//Compound 23a-b/HMBC/pdata/1/2rr") == "Compound_23a-b__HMBC"
    for unsafe in ("uuid//../x/pdata/1/2rr", "uuid// lead/x/2rr", "uuid//a/b;c/2rr"):
        try:
            local_relpath(unsafe)
        except ValueError:
            pass
        else:
            raise AssertionError(f"unsafe path accepted {unsafe}")
    print("selftest ok (seekable + data-descriptor ZIPs, mismatched local extra, corruption, JCAMP, classify, geometry, de-tiling, paths)")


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
    p.add_argument("--params-out", required=True)
    p.add_argument("--expect-rr", type=int)
    p = sub.add_parser("extract")
    p.add_argument("--plan", required=True)
    p.add_argument("--name", required=True)
    p.add_argument("--range-file", required=True)
    p.add_argument("--out", required=True)
    p = sub.add_parser("select")
    p.add_argument("--members-dir", required=True)
    p.add_argument("--all-plan", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--expect", type=int)
    sub.add_parser("selftest")
    args = ap.parse_args()
    {"eocd": cmd_eocd, "plan": cmd_plan, "extract": cmd_extract, "select": cmd_select, "selftest": cmd_selftest}[args.cmd](args)


if __name__ == "__main__":
    main()
