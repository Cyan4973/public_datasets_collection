#!/usr/bin/env python3
"""LINCS L1000 Level-1 LXB (FCS 3.0) decoder for the GSE92742 tarball prefix.

Pure standard library. Subcommands:
  selftest                      synthetic gzip+tar+FCS round trip (incl. GNU
                                longname, pax path, doubled-delimiter escapes,
                                zero HEADER offsets, truncated last member)
  check-license --readme F      NCBI README.ftp public-data sentence
  check-inst-info --inst-info F --sha512sums F
  check-prefix --prefix F       gzip magic/name, pinned first-4-MiB sha256,
                                whole-prefix zlib stream sanity, member count
  build ...                     emit CL1 and RP1ATT uint16 samples + index

The tarball (1,305,567,214,133 bytes) is never fetched in full; download.sh
pulls the fixed leading byte range 0..PREFIX_BYTES-1. The gzip stream is
therefore truncated by construction: decoding stops at the end of the prefix
and the last, partial tar member is dropped.
"""
from __future__ import annotations

import argparse
import collections
import gzip
import hashlib
import io
import json
import os
import struct
import sys
import tarfile
import zlib
from array import array
from pathlib import Path

DATASET_ID = "ncbi_geo_gse92742_l1000_flexmap3d_bead_event_adc_u16"
TARBALL_BYTES = 1_305_567_214_133
PREFIX_BYTES = 671_088_640  # 640 MiB
HEAD_PIN_BYTES = 4_194_304
HEAD_PIN_SHA256 = "728a2cd0f5fb33790fe4d6227858f9067f90d644b0eeee014c60a4ef933e6cd3"
PREFIX_PIN_SHA256 = "2905c4ac52a43e5f64e6328706d84ec13b6103e581fc23a57fe199080bdd8782"  # realized 2026-12-23
GZIP_FNAME = b"uncompressed_Broad_LINCS_Level1_LXB.tar"
FIRST_MEMBER = "uncompressed_Broad_LINCS_Level1_LXB/ASG001_MCF7_24H_X1_B7_DUO52HI53LO_F13.lxb"
INST_INFO_SHA512 = (
    "4c91c838d348f03c50381fbe4e281edb2a45844d0b792780db3642554275e1b2"
    "9ac3fbbc542b9cf4e18858135eeb6d58f1fc8206ae96153a40f083286fca7f16"
)
LICENSE_SENTENCE = (
    "ALL DATA HERE IS PUBLIC, NON-SENSITIVE, UNRESTRICTED SCIENTIFIC DATA SHARING "
    "AMONG SCIENTIFIC COMMUNITIES"
)
MIN_COMPLETE_MEMBERS = 400  # expected ~620-660 complete LXB members in 640 MiB

# Expected FCS layout ($PAR = 11, every $PnB = 32).
EXPECTED_NAMES = ["RID", "DDG", "DBL", "DD", "RP1", "RP1ATT", "CL1", "CL2", "CL3", "AUX1", "TIME"]
KEPT = {"cl1_classification_adc_u16": ("CL1", 7), "rp1att_reporter_adc_u16": ("RP1ATT", 6)}
SERIES_ORDER = ["cl1_classification_adc_u16", "rp1att_reporter_adc_u16"]
ADC_RANGE = 32768

# Degenerate-well policy (verify_lxb.py re-implements the same thresholds).
MIN_EVENTS = 10_000
MAX_TOP_SHARE = 0.80
MIN_DISTINCT = {"cl1_classification_adc_u16": 256, "rp1att_reporter_adc_u16": 32}
MAX_SKIPPED_FRACTION = 0.02
MAX_EXCLUDED_FRACTION = 0.25

CHUNK = 4 * 1024 * 1024


class Skip(Exception):
    """Member is structurally not the expected LXB layout (logged, skipped)."""


class Fatal(Exception):
    pass


# ---------------------------------------------------------------- FCS TEXT

def parse_text(text: bytes) -> dict[str, str]:
    """Split an FCS TEXT segment on its first-byte delimiter.

    A doubled delimiter inside a keyword or value is a literal delimiter
    (FCS 3.0 sec. 3.2.9). Keywords are upper-cased for case-insensitive
    matching.
    """
    if not text:
        raise Skip("empty TEXT segment")
    delim = text[0:1]
    tokens: list[bytes] = []
    cur = bytearray()
    i = 1
    n = len(text)
    while i < n:
        c = text[i:i + 1]
        if c == delim:
            if i + 1 < n and text[i + 1:i + 2] == delim:
                cur += delim
                i += 2
                continue
            tokens.append(bytes(cur))
            cur = bytearray()
            i += 1
            continue
        cur += c
        i += 1
    if cur.strip(b" \0\r\n"):
        tokens.append(bytes(cur))
    if len(tokens) % 2:
        raise Skip("odd number of TEXT tokens")
    out: dict[str, str] = {}
    for k, v in zip(tokens[0::2], tokens[1::2]):
        out[k.decode("latin-1").strip().upper()] = v.decode("latin-1").strip()
    return out


def header_offsets(data: bytes) -> tuple[int, int, int, int]:
    if len(data) < 58 or data[:6] != b"FCS3.0":
        raise Skip(f"not FCS3.0 (magic {data[:6]!r})")
    vals = []
    for a in (10, 18, 26, 34):
        field = data[a:a + 8].strip()
        vals.append(int(field) if field else 0)
    return vals[0], vals[1], vals[2], vals[3]


def decode_lxb(data: bytes) -> tuple[dict, dict[str, array]]:
    """Return (metadata, {series_id: uint16 array}) for one LXB member."""
    ts, te, ds, de = header_offsets(data)
    if ts <= 0 or te <= ts or te >= len(data):
        raise Skip(f"bad TEXT offsets {ts}..{te}")
    kw = parse_text(data[ts:te + 1])
    if kw.get("$DATATYPE", "").upper() != "I":
        raise Skip(f"$DATATYPE={kw.get('$DATATYPE')}")
    if kw.get("$MODE", "").upper() != "L":
        raise Skip(f"$MODE={kw.get('$MODE')}")
    if kw.get("$BYTEORD", "") != "1,2,3,4":
        raise Skip(f"$BYTEORD={kw.get('$BYTEORD')}")
    if kw.get("$CYT", "") != "NextGen":
        raise Skip(f"$CYT={kw.get('$CYT')}")
    try:
        npar = int(kw.get("$PAR", "0"))
        tot = int(kw.get("$TOT", "-1"))
    except ValueError:
        raise Skip("non-integer $PAR/$TOT")
    if npar != len(EXPECTED_NAMES):
        raise Skip(f"$PAR={npar}")
    names = [kw.get(f"$P{i}N", "").upper() for i in range(1, npar + 1)]
    if names != EXPECTED_NAMES:
        raise Skip(f"parameter names {names}")
    for i in range(1, npar + 1):
        if kw.get(f"$P{i}B") != "32":
            raise Skip(f"$P{i}B={kw.get(f'$P{i}B')}")
    for _, (pname, pidx) in KEPT.items():
        if kw.get(f"$P{pidx}R") != str(ADC_RANGE):
            raise Skip(f"$P{pidx}R={kw.get(f'$P{pidx}R')} for {pname}")
    # HEADER DATA offsets; fall back to TEXT when zero (e.g. > 99,999,999).
    try:
        tb = int(kw.get("$BEGINDATA", "0"))
        tend = int(kw.get("$ENDDATA", "0"))
    except ValueError:
        raise Skip("non-integer $BEGINDATA/$ENDDATA")
    if ds == 0 and de == 0:
        ds, de = tb, tend
    elif (tb or tend) and (tb, tend) != (ds, de):
        raise Skip(f"HEADER data {ds}..{de} != TEXT {tb}..{tend}")
    width = npar * 4
    if tot <= 0 or de - ds + 1 != tot * width or de >= len(data) or ds <= te:
        raise Skip(f"DATA {ds}..{de} inconsistent with $TOT={tot} x {width} B (len {len(data)})")
    mv = memoryview(data)[ds:de + 1].cast("I")
    out: dict[str, array] = {}
    for sid, (pname, pidx) in KEPT.items():
        col = mv[pidx - 1::npar]
        if sys.byteorder != "little":
            tmp = array("I", col.tobytes())
            tmp.byteswap()
            col = memoryview(tmp)
        hi = max(col)
        if hi >= ADC_RANGE:
            raise Fatal(f"{pname} value {hi} >= declared $PnR {ADC_RANGE}; uint16 narrowing claim broken")
        out[sid] = array("H", col)
    meta = {
        "tot_events": tot,
        "cytsn": kw.get("$CYTSN", ""),
        "smno": kw.get("$SMNO", ""),
        "op": kw.get("$OP", ""),
    }
    return meta, out


# ---------------------------------------------------------------- tar stream

def _octal(field: bytes) -> int:
    if field and field[0] & 0x80:  # GNU base-256
        return int.from_bytes(bytes([field[0] & 0x7F]) + field[1:], "big")
    s = field.rstrip(b"\0 ").strip()
    return int(s, 8) if s else 0


def _pax_path(data: bytes) -> str | None:
    pos = 0
    path = None
    while pos < len(data):
        sp = data.find(b" ", pos)
        if sp < 0:
            break
        length = int(data[pos:sp])
        rec = data[sp + 1:pos + length - 1]
        k, _, v = rec.partition(b"=")
        if k == b"path":
            path = v.decode("utf-8")
        pos += length
    return path


def iter_tar_gz_prefix(path: Path, stats: dict):
    """Yield (name, bytes) for complete regular members of a truncated .tar.gz."""
    dec = zlib.decompressobj(31)
    buf = bytearray()
    pos = 0
    pending_name: str | None = None
    finished = False
    decompressed = 0
    with open(path, "rb") as fh:
        eof_in = False
        while not finished:
            # Parse as many members as the buffer holds.
            while True:
                if len(buf) - pos < 512:
                    break
                hdr = bytes(buf[pos:pos + 512])
                if hdr == b"\0" * 512:
                    finished = True
                    stats["tar_end_marker"] = True
                    break
                chk = _octal(hdr[148:156])
                calc = sum(hdr[:148]) + 256 + sum(hdr[156:])
                if chk != calc:
                    raise Fatal(f"tar header checksum mismatch at decompressed offset {decompressed - len(buf) + pos}")
                size = _octal(hdr[124:136])
                typ = hdr[156:157]
                padded = (size + 511) // 512 * 512
                if len(buf) - pos < 512 + padded:
                    if eof_in:
                        name = pending_name or hdr[:100].rstrip(b"\0").decode("utf-8", "replace")
                        stats["partial_member"] = name
                        stats["partial_member_have_bytes"] = len(buf) - pos - 512
                        stats["partial_member_size"] = size
                    break
                body = bytes(buf[pos + 512:pos + 512 + size])
                pos += 512 + padded
                if typ == b"L":
                    pending_name = body.rstrip(b"\0").decode("utf-8")
                    continue
                if typ == b"x":
                    p = _pax_path(body)
                    if p:
                        pending_name = p
                    continue
                if typ == b"g":
                    continue
                name = pending_name
                pending_name = None
                if name is None:
                    name = hdr[:100].rstrip(b"\0").decode("utf-8")
                    if hdr[257:263] == b"ustar\0":  # POSIX prefix field
                        prefix = hdr[345:500].rstrip(b"\0").decode("utf-8")
                        if prefix:
                            name = prefix + "/" + name
                stats["members_seen"] += 1
                if typ not in (b"0", b"\0", b"7"):
                    stats["non_regular_members"] += 1
                    continue
                yield name, body
            if finished or (eof_in and len(buf) - pos < 512 + 0):
                break
            if eof_in:
                break
            if pos > 64 * 1024 * 1024:
                del buf[:pos]
                pos = 0
            chunk = fh.read(CHUNK)
            if not chunk:
                eof_in = True
                tail = dec.flush()
                buf += tail
                decompressed += len(tail)
                stats["gzip_stream_complete"] = dec.eof
                continue
            try:
                out = dec.decompress(chunk)
            except zlib.error as exc:
                raise Fatal(f"zlib error inside the prefix: {exc}")
            buf += out
            decompressed += len(out)
            if dec.eof:
                eof_in = True
                stats["gzip_stream_complete"] = True
    stats["decompressed_bytes"] = decompressed


def new_stream_stats() -> dict:
    return {
        "members_seen": 0,
        "non_regular_members": 0,
        "partial_member": None,
        "gzip_stream_complete": False,
        "tar_end_marker": False,
    }


# ---------------------------------------------------------------- policy

def column_stats(col: array) -> dict:
    counts = collections.Counter(col)
    top_value, top_count = counts.most_common(1)[0]
    n = len(col)
    return {
        "min": min(col),
        "max": max(col),
        "distinct": len(counts),
        "top_value": top_value,
        "top_share": round(top_count / n, 6),
        "mean": round(sum(col) / n, 4),
    }


def degenerate_reason(tot: int, stats: dict[str, dict]) -> str | None:
    if tot < MIN_EVENTS:
        return f"near_empty_well tot={tot}<{MIN_EVENTS}"
    for sid in SERIES_ORDER:
        st = stats[sid]
        if st["top_share"] >= MAX_TOP_SHARE:
            return f"{sid} one-value fill {st['top_share']}>={MAX_TOP_SHARE}"
        if st["distinct"] < MIN_DISTINCT[sid]:
            return f"{sid} distinct {st['distinct']}<{MIN_DISTINCT[sid]}"
        if st["min"] == st["max"]:
            return f"{sid} constant"
    return None


# ---------------------------------------------------------------- commands

def load_inst_info(path: Path) -> dict[str, dict]:
    out: dict[str, dict] = {}
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        need = ["inst_id", "rna_plate", "rna_well", "pert_id", "pert_iname", "pert_type", "cell_id"]
        if any(h not in header for h in need):
            raise Fatal(f"inst_info header lacks {need}: {header}")
        idx = {h: header.index(h) for h in header}
        for line in fh:
            parts = line.rstrip("\n").split("\t")
            if len(parts) != len(header):
                continue
            out[parts[idx["inst_id"]]] = {h: parts[idx[h]] for h in need}
    return out


def cmd_check_license(args) -> None:
    text = Path(args.readme).read_text(encoding="latin-1")
    if LICENSE_SENTENCE not in " ".join(text.split()):
        raise Fatal("README.ftp no longer carries the NCBI public-data sentence")
    print("license_check=ok (NCBI README.ftp public-data sentence present)")


def cmd_check_inst_info(args) -> None:
    sums = gzip.decompress(Path(args.sha512sums).read_bytes()).decode()
    expected = None
    for line in sums.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1] == "GSE92742_Broad_LINCS_inst_info.txt.gz":
            expected = parts[0]
    if expected != INST_INFO_SHA512:
        raise Fatal(f"SHA512SUMS entry for inst_info changed: {expected}")
    tarball_line = [l for l in sums.splitlines() if l.endswith("GSE92742_Broad_LINCS_Level1_LXB_n1403502.tar.gz")]
    if not tarball_line:
        raise Fatal("SHA512SUMS lacks the Level-1 LXB tarball entry")
    h = hashlib.sha512(Path(args.inst_info).read_bytes()).hexdigest()
    if h != INST_INFO_SHA512:
        raise Fatal(f"inst_info sha512 mismatch: {h}")
    info = load_inst_info(Path(args.inst_info))
    if len(info) < 1_000_000:
        raise Fatal(f"inst_info has only {len(info)} instances")
    print(f"inst_info=ok sha512 matches SHA512SUMS; instances={len(info)}")


def cmd_check_prefix(args) -> None:
    p = Path(args.prefix)
    size = p.stat().st_size
    if size != PREFIX_BYTES:
        raise Fatal(f"prefix size {size} != {PREFIX_BYTES}")
    with open(p, "rb") as fh:
        head = fh.read(HEAD_PIN_BYTES)
    if head[:2] != b"\x1f\x8b" or head[2] != 8:
        raise Fatal(f"not a deflate gzip stream: {head[:4].hex()}")
    if GZIP_FNAME not in head[:128]:
        raise Fatal("gzip FNAME is not uncompressed_Broad_LINCS_Level1_LXB.tar")
    hh = hashlib.sha256(head).hexdigest()
    if hh != HEAD_PIN_SHA256:
        raise Fatal(f"first 4 MiB sha256 {hh} != pinned {HEAD_PIN_SHA256}")
    stats = new_stream_stats()
    complete = 0
    first = None
    lxb_bytes = 0
    for name, body in iter_tar_gz_prefix(p, stats):
        if first is None:
            first = name
        if name.endswith(".lxb"):
            if body[:6] != b"FCS3.0":
                raise Fatal(f"{name}: member is not FCS3.0")
            complete += 1
            lxb_bytes += len(body)
    if first != FIRST_MEMBER:
        raise Fatal(f"first member {first!r} != {FIRST_MEMBER!r}")
    if stats["gzip_stream_complete"]:
        raise Fatal("gzip stream ended inside the 640 MiB prefix; unexpected for a 1.3 TB member")
    if complete < MIN_COMPLETE_MEMBERS:
        raise Fatal(f"only {complete} complete LXB members (< {MIN_COMPLETE_MEMBERS})")
    full = hashlib.sha256()
    with open(p, "rb") as fh:
        for chunk in iter(lambda: fh.read(CHUNK), b""):
            full.update(chunk)
    if full.hexdigest() != PREFIX_PIN_SHA256:
        raise Fatal(f"prefix sha256 {full.hexdigest()} != pinned {PREFIX_PIN_SHA256}")
    print(json.dumps({
        "prefix_check": "ok",
        "prefix_bytes": size,
        "prefix_sha256": full.hexdigest(),
        "head_4mib_sha256": hh,
        "complete_lxb_members": complete,
        "lxb_bytes": lxb_bytes,
        "decompressed_bytes": stats["decompressed_bytes"],
        "partial_member": stats["partial_member"],
    }))


def cmd_build(args) -> None:
    data_root = Path(args.data_root).resolve()
    samples_dir = Path(args.samples_dir)
    index_path = Path(args.index)
    stats_path = Path(args.stats)
    for sid in SERIES_ORDER:
        d = samples_dir / sid
        d.mkdir(parents=True, exist_ok=True)
        for old in d.glob("*.bin"):
            old.unlink()
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    inst = load_inst_info(Path(args.inst_info))
    stream = new_stream_stats()
    skipped: list[dict] = []
    excluded: list[dict] = []
    rows: list[dict] = []
    seen: set[str] = set()
    plates = collections.Counter()
    cytsn = collections.Counter()
    lxb_complete = 0
    for name, body in iter_tar_gz_prefix(Path(args.prefix), stream):
        if not name.endswith(".lxb"):
            skipped.append({"member": name, "reason": "not an .lxb member"})
            continue
        lxb_complete += 1
        base = name.rsplit("/", 1)[-1][:-4]
        if base in seen:
            raise Fatal(f"duplicate member basename {base}")
        seen.add(base)
        try:
            meta, cols = decode_lxb(body)
        except Skip as exc:
            skipped.append({"member": name, "reason": str(exc)})
            print(f"skip {name}: {exc}")
            continue
        cstats = {sid: column_stats(cols[sid]) for sid in SERIES_ORDER}
        reason = degenerate_reason(meta["tot_events"], cstats)
        if reason:
            excluded.append({"member": name, "reason": reason})
            print(f"exclude {name}: {reason}")
            continue
        plate, _, well = base.rpartition("_")
        inst_id = f"{plate}:{well}"
        info = inst.get(inst_id, {})
        plates[plate] += 1
        cytsn[meta["cytsn"]] += 1
        for sid in SERIES_ORDER:
            out = samples_dir / sid / f"{base}.bin"
            raw = cols[sid].tobytes() if sys.byteorder == "little" else _swapped(cols[sid])
            out.write_bytes(raw)
            st = cstats[sid]
            rows.append({
                "dataset_id": DATASET_ID,
                "series_id": sid,
                "sample_path": os.path.relpath(out.resolve(), data_root),
                "numeric_kind": "uint",
                "bit_width": 16,
                "endianness": "little",
                "element_size_bytes": 2,
                "sample_size_bytes": len(raw),
                "value_count": len(cols[sid]),
                "source_member": name,
                "fcs_parameter": KEPT[sid][0],
                "fcs_parameter_index": KEPT[sid][1],
                "plate": plate,
                "well": well,
                "inst_id": inst_id,
                "in_inst_info": bool(info),
                "pert_type": info.get("pert_type"),
                "pert_iname": info.get("pert_iname"),
                "cell_id": info.get("cell_id"),
                "tot_events": meta["tot_events"],
                "cytsn": meta["cytsn"],
                "sha256": hashlib.sha256(raw).hexdigest(),
                **st,
            })
    if stream["gzip_stream_complete"]:
        raise Fatal("gzip stream ended inside the prefix (unexpected)")
    if lxb_complete < args.min_members:
        raise Fatal(f"only {lxb_complete} complete LXB members")
    if len(skipped) > MAX_SKIPPED_FRACTION * lxb_complete:
        raise Fatal(f"{len(skipped)} structurally skipped members (> {MAX_SKIPPED_FRACTION:.0%})")
    if len(excluded) > MAX_EXCLUDED_FRACTION * lxb_complete:
        raise Fatal(f"{len(excluded)} degenerate wells (> {MAX_EXCLUDED_FRACTION:.0%})")
    with open(index_path, "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    per_series = {}
    for sid in SERIES_ORDER:
        rs = [r for r in rows if r["series_id"] == sid]
        vc = sorted(r["value_count"] for r in rs)
        per_series[sid] = {
            "samples": len(rs),
            "values": sum(vc),
            "bytes": sum(r["sample_size_bytes"] for r in rs),
            "median_values": vc[len(vc) // 2] if vc else 0,
            "global_max": max((r["max"] for r in rs), default=None),
        }
    summary = {
        "dataset_id": DATASET_ID,
        "prefix_bytes": Path(args.prefix).stat().st_size,
        "decompressed_bytes": stream["decompressed_bytes"],
        "tar_members_seen": stream["members_seen"],
        "complete_lxb_members": lxb_complete,
        "partial_trailing_member": stream["partial_member"],
        "kept_wells": len(rows) // len(SERIES_ORDER),
        "skipped_structural": skipped,
        "excluded_degenerate": excluded,
        "plates": dict(plates),
        "cytsn": dict(cytsn),
        "kept_in_inst_info": sum(1 for r in rows if r["in_inst_info"]) // len(SERIES_ORDER),
        "series": per_series,
    }
    stats_path.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k not in ("skipped_structural", "excluded_degenerate")}, sort_keys=True))
    print(f"skipped={len(skipped)} excluded={len(excluded)}")


def _swapped(a: array) -> bytes:
    b = array("H", a)
    b.byteswap()
    return b.tobytes()


# ---------------------------------------------------------------- selftest

def make_fcs(tot: int, cols: list[list[int]], zero_header_data: bool = False, op: str = "CM/AP",
             names: list[str] | None = None, ranges: dict[int, int] | None = None) -> bytes:
    names = names or ["RID", "DDG", "DBL", "DD", "RP1", "RP1ATT", "CL1", "CL2", "CL3", "Aux1", "TIME"]
    ranges = ranges or {}
    npar = len(names)
    data = b"".join(struct.pack("<" + "I" * npar, *[cols[p][e] for p in range(npar)]) for e in range(tot))

    def text_for(bd: int, ed: int) -> bytes:
        kv = [("$TOT", f"{tot:010d}"), ("$BEGINDATA", f"{bd:010d}"), ("$ENDDATA", f"{ed:010d}"),
              ("$BYTEORD", "1,2,3,4"), ("$DATATYPE", "I"), ("$mode", "L"), ("$PAR", str(npar))]
        for i, n in enumerate(names, 1):
            kv += [(f"$P{i}B", "32"), (f"$P{i}R", str(ranges.get(i, 32768))), (f"$P{i}N", n)]
        kv += [("$CYT", "NextGen"), ("$CYTSN", "SYNTH001"), ("$OP", op)]
        s = "/" + "".join(f"{k.replace('/', '//')}/{v.replace('/', '//')}/" for k, v in kv)
        return s.encode("latin-1")

    ts = 58
    tl = len(text_for(0, 0))
    bd = ts + tl + 100
    ed = bd + len(data) - 1
    text = text_for(bd, ed)
    assert len(text) == tl
    te = ts + len(text) - 1
    hd = (bd, ed) if not zero_header_data else (0, 0)
    header = b"FCS3.0    " + b"".join(f"{v:8d}".encode() for v in (ts, te, hd[0], hd[1], 0, 0))
    body = header + text + b"\0" * (bd - ts - len(text)) + data + b"00000000"
    return body


def cmd_selftest(_args) -> None:
    import random
    rnd = random.Random(7)
    tot = 12_000
    files = {}
    expect = {}
    for k in range(4):
        cols = [[rnd.randrange(0, 501) for _ in range(tot)] for _ in range(11)]
        cols[4] = [rnd.randrange(0, 1 << 20) for _ in range(tot)]  # RP1 can exceed 16 bits
        cols[5] = [rnd.randrange(0, 4000) for _ in range(tot)]  # RP1ATT
        cols[6] = [rnd.randrange(0, 32768) for _ in range(tot)]  # CL1
        files[k] = make_fcs(tot, cols, zero_header_data=(k == 1))
        expect[k] = (cols[6], cols[5])
    # TEXT parse with doubled delimiter
    kw = parse_text(b"/$OP/CM//AP/$mode/L/")
    assert kw == {"$OP": "CM/AP", "$MODE": "L"}, kw
    for k in range(4):
        meta, out = decode_lxb(files[k])
        assert meta["tot_events"] == tot
        assert list(out["cl1_classification_adc_u16"]) == expect[k][0]
        assert list(out["rp1att_reporter_adc_u16"]) == expect[k][1]
    # wrong layout -> Skip
    bad = make_fcs(50, [[1] * 50 for _ in range(11)], ranges={7: 65536})
    try:
        decode_lxb(bad)
        raise AssertionError("expected Skip for $P7R")
    except Skip:
        pass
    # out-of-range value -> Fatal
    cols = [[0] * 20 for _ in range(11)]
    cols[6][3] = 40000
    try:
        decode_lxb(make_fcs(20, cols))
        raise AssertionError("expected Fatal for CL1 >= 32768")
    except Fatal:
        pass
    # tar with GNU longname, pax path, a dir and a regular member; then
    # truncate the gzip stream inside the last member.
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w", format=tarfile.GNU_FORMAT) as tf:
        d = tarfile.TarInfo("top")
        d.type = tarfile.DIRTYPE
        tf.addfile(d)
        ti = tarfile.TarInfo("top/" + "L" * 120 + "_A01.lxb")
        ti.size = len(files[0])
        tf.addfile(ti, io.BytesIO(files[0]))
        ti = tarfile.TarInfo("top/short_B02.lxb")
        ti.size = len(files[1])
        tf.addfile(ti, io.BytesIO(files[1]))
    pax = io.BytesIO()
    with tarfile.open(fileobj=pax, mode="w", format=tarfile.PAX_FORMAT) as tf:
        ti = tarfile.TarInfo("top/pax_\u00e9_C03.lxb")
        ti.size = len(files[2])
        tf.addfile(ti, io.BytesIO(files[2]))
        ti = tarfile.TarInfo("top/last_D04.lxb")
        ti.size = len(files[3])
        tf.addfile(ti, io.BytesIO(files[3]))
    # strip the end-of-archive blocks of the first archive and append the second
    a = raw.getvalue()
    end = len(a)
    while a[end - 512:end] == b"\0" * 512:
        end -= 512
    tar_bytes = a[:end] + pax.getvalue()
    gz = gzip.compress(tar_bytes, compresslevel=6)
    cut = int(len(gz) * 0.93)
    tmp = Path(os.environ.get("TMPDIR", "/tmp")) / f"l1000_selftest_{os.getpid()}.tar.gz"
    try:
        tmp.write_bytes(gz[:cut])
        st = new_stream_stats()
        got = [(n, b) for n, b in iter_tar_gz_prefix(tmp, st) if n.endswith(".lxb")]
        names = [n for n, _ in got]
        assert names == ["top/" + "L" * 120 + "_A01.lxb", "top/short_B02.lxb", "top/pax_\u00e9_C03.lxb"], names
        assert [b for _, b in got] == [files[0], files[1], files[2]]
        assert st["partial_member"] == "top/last_D04.lxb", st
        assert not st["gzip_stream_complete"]
        # full (untruncated) stream also parses and sees the end marker
        tmp.write_bytes(gz)
        st = new_stream_stats()
        got = [n for n, _ in iter_tar_gz_prefix(tmp, st) if n.endswith(".lxb")]
        assert len(got) == 4 and st["tar_end_marker"], (got, st)
    finally:
        tmp.unlink(missing_ok=True)
    # degenerate policy
    good = {s: {"top_share": 0.01, "distinct": 5000, "min": 0, "max": 9} for s in SERIES_ORDER}
    assert degenerate_reason(60000, good) is None
    assert degenerate_reason(5000, good).startswith("near_empty")
    fill = dict(good)
    fill["rp1att_reporter_adc_u16"] = {"top_share": 0.9, "distinct": 5000, "min": 0, "max": 9}
    assert degenerate_reason(60000, fill)
    print("selftest=ok (FCS TEXT escapes, HEADER/TEXT offsets, layout Skip, range Fatal, GNU longname, pax path, truncated gzip)")


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    s = sub.add_parser("check-license")
    s.add_argument("--readme", required=True)
    s = sub.add_parser("check-inst-info")
    s.add_argument("--inst-info", required=True)
    s.add_argument("--sha512sums", required=True)
    s = sub.add_parser("check-prefix")
    s.add_argument("--prefix", required=True)
    s = sub.add_parser("build")
    for k in ("prefix", "inst-info", "samples-dir", "index", "stats", "data-root"):
        s.add_argument("--" + k, required=True)
    s.add_argument("--min-members", type=int, default=MIN_COMPLETE_MEMBERS, help="testing only")
    args = ap.parse_args()
    try:
        {
            "selftest": cmd_selftest,
            "check-license": cmd_check_license,
            "check-inst-info": cmd_check_inst_info,
            "check-prefix": cmd_check_prefix,
            "build": cmd_build,
        }[args.cmd](args)
    except Fatal as exc:
        print(f"FATAL: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
