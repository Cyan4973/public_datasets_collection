#!/usr/bin/env python3
"""Decode NCBI CDD (scope C, NCBI-curated `cd` models) RPS-BLAST PSSMs to int16.

Subcommands:
  build     stream Cdd_NCBI_LE.tar.gz, extract the .rps/.pin/.phr/.aux members
            of every volume, decode one PSSM per domain model, write samples
            and the sample index
  verify    independently re-stream the tarball (member SHA-256), re-decode
            the extracted members with a different code path, and compare
            every sample byte-for-byte; check index, manifest and stats
  selftest  build + verify a synthetic two-volume RPS database in a temp dir

Pure standard library. All binary layouts were confirmed on the CDD v3.22
volume Cdd_NCBI.00 (see README.md):
  .rps  Int4 LE magic (0x1e17 = 28-letter alphabet), Int4 LE num_profiles,
        Int4 LE start_offsets[num_profiles + 1] (units: columns), then
        concatenated columns of 28 Int4 LE scores. Each profile occupies
        model_length + 1 columns; the extra trailing column is an RPS-BLAST
        delimiter filled with -32767 and is dropped.
  .aux  text: matrix, gap open, gap extend, 4 unused, scale; then per profile
        "<length> <K>".
  .pin  BLAST db v5 (or v4) index, big-endian Int4 (total length Int8 LE).
  .phr  BER-encoded Blast-def-line-set; title starts with the accession and the
        seq-id is gnl|CDD|<PSSM-Id>.
"""
from __future__ import annotations

import argparse
import array
import collections
import gzip
import hashlib
import json
import os
import re
import shutil
import statistics
import struct
import sys
import tarfile
import tempfile
import tomllib
from pathlib import Path

DATASET_ID = "ncbi_cdd_ncbi_curated_domain_pssm_scores_i16"
SERIES_ID = "ncbi_cdd_ncbi_curated_domain_pssm_scores_i16"
RPS_MAGIC_28 = 0x1E17
ROWS = 28
DELIMITER_VALUE = -32767
SENTINEL_VALUE = -32768  # BLAST_SCORE_MIN == INT2_MIN
MEMBER_RE = re.compile(r"^(?:\./)?Cdd_NCBI\.(\d{2})\.(rps|pin|phr|aux)$")
ANY_MEMBER_RE = re.compile(r"^(?:\./)?Cdd_NCBI\.(\d{2})\.([a-z]+)$")
KEPT_EXTS = ("aux", "phr", "pin", "rps")
NCBISTDAA = "-ABCDEFGHIKLMNPQRSTVWXYZU*OJ"
EXPECTED_RELEASE = "cdd version 3.22"
EXPECTED_INFO_LINE = "21403 models curated by NCBI/CDD"
MAX_SENTINEL_SHARE = 0.80


def log(msg: str) -> None:
    print(msg, flush=True)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 22), b""):
            h.update(chunk)
    return h.hexdigest()


def relative_to_data(path: Path, data_root: Path) -> str:
    return str(path.resolve().relative_to(data_root.resolve()))


# --------------------------------------------------------------------------
# metadata
# --------------------------------------------------------------------------

def check_cdd_info(path: Path) -> str:
    text = path.read_text(encoding="ascii")
    if EXPECTED_RELEASE not in text or EXPECTED_INFO_LINE not in text:
        raise SystemExit(f"cdd.info does not identify {EXPECTED_RELEASE!r} / {EXPECTED_INFO_LINE!r}")
    return text


def load_cddid(path: Path) -> dict[str, tuple[int, str, int]]:
    out: dict[str, tuple[int, str, int]] = {}
    with gzip.open(path, "rt", encoding="utf-8", errors="replace") as fh:
        for lineno, line in enumerate(fh, 1):
            parts = line.rstrip("\n").split("\t")
            if len(parts) != 5:
                raise SystemExit(f"cddid.tbl line {lineno}: expected 5 tab fields, got {len(parts)}")
            pssm_id, acc, short, _desc, length = parts
            if acc in out:
                raise SystemExit(f"cddid.tbl duplicate accession {acc}")
            out[acc] = (int(pssm_id), short, int(length))
    return out


# --------------------------------------------------------------------------
# build-side decoders
# --------------------------------------------------------------------------

def parse_pin(data: bytes) -> dict:
    pos = 0

    def i4() -> int:
        nonlocal pos
        (v,) = struct.unpack_from(">i", data, pos)
        pos += 4
        return v

    def string() -> bytes:
        nonlocal pos
        n = i4()
        if n < 0 or pos + n > len(data):
            raise ValueError("bad .pin string length")
        v = data[pos:pos + n]
        pos += n
        return v

    version = i4()
    if version not in (4, 5):
        raise ValueError(f"unsupported BLAST db version {version}")
    dbtype = i4()
    if dbtype != 1:
        raise ValueError(f".pin is not a protein db (type {dbtype})")
    volume = i4() if version == 5 else None
    title = string().decode("ascii")
    lmdb = string().decode("ascii") if version == 5 else None
    date = string().rstrip(b"\0").decode("ascii")
    nseq = i4()
    (total_len,) = struct.unpack_from("<q", data, pos)
    pos += 8
    max_len = i4()
    hoff = struct.unpack_from(f">{nseq + 1}i", data, pos)
    pos += 4 * (nseq + 1)
    soff = struct.unpack_from(f">{nseq + 1}i", data, pos)
    pos += 4 * (nseq + 1)
    if pos != len(data):
        raise ValueError(f".pin trailing bytes: parsed {pos} of {len(data)}")
    if hoff[0] != 0 or any(b < a for a, b in zip(hoff, hoff[1:])):
        raise ValueError(".pin header offsets not monotone from 0")
    if any(b <= a for a, b in zip(soff, soff[1:])):
        raise ValueError(".pin sequence offsets not strictly increasing")
    # protein sequences are stored with one NUL separator byte before each
    seq_lengths = [soff[i + 1] - soff[i] - 1 for i in range(nseq)]
    if sum(seq_lengths) != total_len or max(seq_lengths) != max_len:
        raise ValueError(".pin total/max residue counts disagree with offsets")
    return {
        "version": version, "volume": volume, "title": title, "lmdb": lmdb,
        "date": date, "nseq": nseq, "hoff": hoff, "seq_lengths": seq_lengths,
    }


def ber_length(blob: bytes, pos: int) -> tuple[int, int]:
    first = blob[pos]
    pos += 1
    if first < 0x80:
        return first, pos
    n = first & 0x7F
    if n == 0 or n > 4:
        raise ValueError("unsupported BER length form")
    return int.from_bytes(blob[pos:pos + n], "big"), pos + n


def parse_defline(blob: bytes) -> tuple[str, int, str]:
    """Return (accession, pssm_id, title) from one BER Blast-def-line-set."""
    # Blast-def-line-set SEQUENCE(indef) / Blast-def-line SEQUENCE(indef) /
    # title [0](indef) VisibleString
    prefix = b"\x30\x80\x30\x80\xa0\x80\x1a"
    if not blob.startswith(prefix):
        raise ValueError("unexpected defline prefix")
    n, pos = ber_length(blob, len(prefix))
    title = blob[pos:pos + n].decode("latin-1")
    acc = title.split(",", 1)[0].strip()
    if not re.fullmatch(r"[A-Za-z]+\d+", acc):
        raise ValueError(f"cannot read accession from title {title[:60]!r}")
    # seq-id general Dbtag { db "CDD", tag id INTEGER }
    marker = b"\x1a\x03CDD\x00\x00\xa1\x80\xa0\x80\x02"
    k = blob.find(marker, pos + n)
    if k < 0:
        raise ValueError(f"{acc}: gnl|CDD| seq-id not found")
    k += len(marker)
    ilen = blob[k]
    if not 1 <= ilen <= 4:
        raise ValueError(f"{acc}: bad INTEGER length {ilen}")
    pssm_id = int.from_bytes(blob[k + 1:k + 1 + ilen], "big", signed=True)
    return acc, pssm_id, title


def parse_aux(text: str) -> dict:
    tok = text.split()
    if len(tok) < 8 or (len(tok) - 8) % 2:
        raise ValueError("malformed .aux")
    lengths = [int(tok[8 + 2 * i]) for i in range((len(tok) - 8) // 2)]
    return {"matrix": tok[0], "gap_open": int(tok[1]), "gap_extend": int(tok[2]),
            "scale": float(tok[7]), "lengths": lengths}


def rps_header(data: bytes) -> tuple[int, int, tuple[int, ...], int]:
    magic, nprof = struct.unpack_from("<ii", data, 0)
    offs = struct.unpack_from(f"<{nprof + 1}i", data, 8)
    hdr = 8 + 4 * (nprof + 1)
    return magic, nprof, offs, hdr


# --------------------------------------------------------------------------
# build
# --------------------------------------------------------------------------

def extract_members(archive: Path, dest: Path) -> tuple[list[dict], dict[str, str]]:
    """Stream the tarball, write the kept members under fixed local names."""
    dest.mkdir(parents=True, exist_ok=True)
    listing: list[dict] = []
    hashes: dict[str, str] = {}
    with tarfile.open(archive, mode="r|gz") as tf:
        for member in tf:
            listing.append({"name": member.name, "size": member.size, "type": member.type.decode()})
            m = MEMBER_RE.match(member.name)
            if not m or not member.isfile():
                continue
            local = dest / f"Cdd_NCBI.{m.group(1)}.{m.group(2)}"
            src = tf.extractfile(member)
            assert src is not None
            h = hashlib.sha256()
            tmp = local.with_suffix(local.suffix + ".part")
            with open(tmp, "wb") as out:
                while True:
                    chunk = src.read(1 << 22)
                    if not chunk:
                        break
                    h.update(chunk)
                    out.write(chunk)
            if tmp.stat().st_size != member.size:
                raise SystemExit(f"short extract for {member.name}")
            tmp.replace(local)
            hashes[local.name] = h.hexdigest()
            log(f"extracted {local.name} bytes={member.size}")
    return listing, hashes


def volumes_from_listing(listing: list[dict]) -> list[str]:
    exts: dict[str, set[str]] = collections.defaultdict(set)
    for item in listing:
        m = ANY_MEMBER_RE.match(item["name"])
        if m:
            exts[m.group(1)].add(m.group(2))
    vols = sorted(exts)
    if not vols:
        raise SystemExit("no Cdd_NCBI.NN.* members in archive")
    if vols != [f"{i:02d}" for i in range(len(vols))]:
        raise SystemExit(f"volume numbering not contiguous: {vols}")
    for v in vols:
        missing = set(KEPT_EXTS) - exts[v]
        if missing:
            raise SystemExit(f"volume {v} lacks members {sorted(missing)}")
    return vols


def decode_volume(vdir: Path, vol: str) -> list[dict]:
    """Return one record per profile with decoded int16 sample bytes."""
    base = vdir / f"Cdd_NCBI.{vol}"
    rps = Path(f"{base}.rps").read_bytes()
    pin = parse_pin(Path(f"{base}.pin").read_bytes())
    phr = Path(f"{base}.phr").read_bytes()
    aux = parse_aux(Path(f"{base}.aux").read_text(encoding="ascii"))
    if aux["matrix"] != "BLOSUM62" or aux["scale"] != 100.0:
        raise SystemExit(f"volume {vol}: unexpected aux matrix/scale {aux['matrix']} {aux['scale']}")
    magic, nprof, offs, hdr = rps_header(rps)
    if magic != RPS_MAGIC_28:
        raise SystemExit(f"volume {vol}: rps magic {magic:#x} != {RPS_MAGIC_28:#x}")
    if not (nprof == pin["nseq"] == len(aux["lengths"])):
        raise SystemExit(f"volume {vol}: profile counts rps={nprof} pin={pin['nseq']} aux={len(aux['lengths'])}")
    if offs[0] != 0 or len(rps) != hdr + offs[-1] * ROWS * 4:
        raise SystemExit(f"volume {vol}: rps size/offsets inconsistent")
    if pin["hoff"][-1] != len(phr):
        raise SystemExit(f"volume {vol}: .phr size {len(phr)} != pin header end {pin['hoff'][-1]}")
    ints = array.array("i")
    ints.frombytes(memoryview(rps)[hdr:])
    if sys.byteorder != "little":
        ints.byteswap()
    records = []
    for i in range(nprof):
        ncols = offs[i + 1] - offs[i]
        length = ncols - 1
        acc, pssm_id, _title = parse_defline(phr[pin["hoff"][i]:pin["hoff"][i + 1]])
        if not (length == aux["lengths"][i] == pin["seq_lengths"][i]) or length < 1:
            raise SystemExit(f"volume {vol} profile {i} {acc}: columns-1={length} aux={aux['lengths'][i]} pin={pin['seq_lengths'][i]}")
        start = offs[i] * ROWS
        kept = ints[start:start + length * ROWS]
        delim = ints[start + length * ROWS:start + ncols * ROWS]
        if any(v != DELIMITER_VALUE for v in delim):
            raise SystemExit(f"volume {vol} profile {i} {acc}: trailing column is not the -32767 delimiter")
        lo, hi = min(kept), max(kept)
        if lo < -32768 or hi > 32767:
            raise SystemExit(f"volume {vol} profile {i} {acc}: value outside int16 [{lo}, {hi}]; refusing to clip")
        shorts = array.array("h", kept)
        if sys.byteorder != "little":
            shorts.byteswap()
        records.append({
            "volume": vol, "ordinal": i, "accession": acc, "pssm_id": pssm_id,
            "columns": length, "payload": shorts.tobytes(), "min": lo, "max": hi,
            "sentinels": kept.count(SENTINEL_VALUE),
            "delimiter_values_kept": kept.count(DELIMITER_VALUE),
        })
    return records


def build(args: argparse.Namespace) -> None:
    data_root = Path(args.data_root)
    downloads = Path(args.downloads)
    extracted = Path(args.extracted)
    samples_root = Path(args.samples_dir)
    series_dir = samples_root / SERIES_ID
    index_path = Path(args.index)
    stats_path = Path(args.stats)

    info_text = check_cdd_info(downloads / "cdd.info")
    cddid = load_cddid(downloads / "cddid.tbl.gz")
    log(f"cddid rows={len(cddid)}")

    if extracted.exists():
        shutil.rmtree(extracted)
    listing, member_hashes = extract_members(downloads / "Cdd_NCBI_LE.tar.gz", extracted)
    vols = volumes_from_listing(listing)
    log(f"volumes={vols}")

    if series_dir.exists():
        shutil.rmtree(series_dir)
    series_dir.mkdir(parents=True)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)

    rows = []
    seen: set[str] = set()
    prefixes = collections.Counter()
    cddid_missing = []
    slot_sentinel = [0] * ROWS
    total_values = 0
    total_sentinels = 0
    total_delim_kept = 0
    per_volume = {}
    agg = hashlib.sha256()
    for vol in vols:
        recs = decode_volume(extracted, vol)
        per_volume[vol] = len(recs)
        for r in recs:
            acc = r["accession"]
            if acc in seen:
                raise SystemExit(f"duplicate accession {acc}")
            seen.add(acc)
            prefixes[re.match(r"[A-Za-z]+", acc).group(0)] += 1
            ref = cddid.get(acc)
            if ref is None:
                cddid_missing.append(acc)
            else:
                if ref[0] != r["pssm_id"]:
                    raise SystemExit(f"{acc}: PSSM-Id {r['pssm_id']} != cddid {ref[0]}")
                if ref[2] != r["columns"]:
                    raise SystemExit(f"{acc}: columns {r['columns']} != cddid length {ref[2]}")
            payload = r["payload"]
            vc = len(payload) // 2
            sh = array.array("h")
            sh.frombytes(payload)
            if sys.byteorder != "little":
                sh.byteswap()
            for slot in range(ROWS):
                slot_sentinel[slot] += sh[slot::ROWS].count(SENTINEL_VALUE)
            path = series_dir / f"{acc}.i16le"
            path.write_bytes(payload)
            digest = hashlib.sha256(payload).hexdigest()
            agg.update(digest.encode())
            total_values += vc
            total_sentinels += r["sentinels"]
            total_delim_kept += r["delimiter_values_kept"]
            rows.append({
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": relative_to_data(path, data_root),
                "numeric_kind": "int",
                "bit_width": 16,
                "endianness": "little",
                "element_size_bytes": 2,
                "sample_size_bytes": len(payload),
                "value_count": vc,
                "shape": [r["columns"], ROWS],
                "axes": ["domain_model_column", "ncbistdaa_letter"],
                "accession": acc,
                "pssm_id": r["pssm_id"],
                "rps_volume": vol,
                "rps_ordinal": r["ordinal"],
                "min": r["min"],
                "max": r["max"],
                "sentinel_count": r["sentinels"],
                "sha256": digest,
            })
    with open(index_path, "w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")

    counts = [row["value_count"] for row in rows]
    stats = {
        "dataset_id": DATASET_ID,
        "cdd_info": info_text.strip().splitlines(),
        "archive_members": listing,
        "kept_member_sha256": member_hashes,
        "volumes": per_volume,
        "sample_count": len(rows),
        "total_values": total_values,
        "total_size_bytes": 2 * total_values,
        "median_sample_values": statistics.median(counts),
        "minimum_sample_values": min(counts),
        "maximum_sample_values": max(counts),
        "accession_prefixes": dict(prefixes),
        "cddid_missing_accessions": cddid_missing,
        "cddid_cd_rows": sum(1 for a in cddid if a.startswith("cd")),
        "sentinel_value": SENTINEL_VALUE,
        "sentinel_count": total_sentinels,
        "sentinel_share": total_sentinels / total_values,
        "sentinel_count_by_ncbistdaa_slot": dict(zip(NCBISTDAA, slot_sentinel)),
        "delimiter_value_count_inside_kept_columns": total_delim_kept,
        "global_min": min(row["min"] for row in rows),
        "global_max": max(row["max"] for row in rows),
        "aggregate_sha256_of_sample_sha256": agg.hexdigest(),
    }
    stats_path.write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n")
    log(json.dumps({k: stats[k] for k in (
        "sample_count", "total_values", "total_size_bytes", "median_sample_values",
        "minimum_sample_values", "accession_prefixes", "sentinel_share",
        "global_min", "global_max", "volumes")}, sort_keys=True))
    log(f"cddid_missing={len(cddid_missing)} {cddid_missing[:10]}")
    log(f"sentinel_by_slot={stats['sentinel_count_by_ncbistdaa_slot']}")
    if stats["sentinel_share"] >= MAX_SENTINEL_SHARE:
        raise SystemExit("sentinel share >= 80%")


# --------------------------------------------------------------------------
# verify (independent decode path)
# --------------------------------------------------------------------------

def v_pin(data: bytes) -> tuple[int, list[int], list[int]]:
    ver, typ = struct.unpack(">ii", data[:8])
    p = 8 + (4 if ver == 5 else 0)
    for _ in range(3 if ver == 5 else 2):
        (n,) = struct.unpack(">i", data[p:p + 4])
        p += 4 + n
    nseq = struct.unpack(">i", data[p:p + 4])[0]
    p += 4 + 8 + 4
    arr = list(struct.unpack(f">{2 * (nseq + 1)}i", data[p:p + 8 * (nseq + 1)]))
    hoff, soff = arr[:nseq + 1], arr[nseq + 1:]
    return nseq, hoff, [b - a - 1 for a, b in zip(soff, soff[1:])]


V_ACC = re.compile(rb"\x1a(?:[\x00-\x7f]|\x81.|\x82..)([A-Za-z]+\d+),", re.S)
V_ID = re.compile(rb"\x1a\x03CDD\x00\x00\xa1\x80\xa0\x80\x02([\x01-\x04])", re.S)


def verify(args: argparse.Namespace) -> None:
    data_root = Path(args.data_root)
    downloads = Path(args.downloads)
    extracted = Path(args.extracted)
    index_path = Path(args.index)
    stats_path = Path(args.stats)
    stats = json.loads(stats_path.read_text())
    problems: list[str] = []

    check_cdd_info(downloads / "cdd.info")
    cddid = load_cddid(downloads / "cddid.tbl.gz")

    # 1. re-stream the archive and hash the kept members independently
    stream_hashes = {}
    with tarfile.open(downloads / "Cdd_NCBI_LE.tar.gz", mode="r|gz") as tf:
        for member in tf:
            m = MEMBER_RE.match(member.name)
            if m and member.isfile():
                h = hashlib.sha256()
                src = tf.extractfile(member)
                for chunk in iter(lambda: src.read(1 << 22), b""):
                    h.update(chunk)
                stream_hashes[f"Cdd_NCBI.{m.group(1)}.{m.group(2)}"] = h.hexdigest()
    if stream_hashes != stats["kept_member_sha256"]:
        problems.append("archive member hashes differ from build stats")
    for name, digest in stream_hashes.items():
        if sha256_file(extracted / name) != digest:
            problems.append(f"extracted {name} differs from archive member")
    vols = sorted({n.split(".")[1] for n in stream_hashes})
    log(f"verify: members re-hashed={len(stream_hashes)} volumes={vols}")

    rows = [json.loads(line) for line in index_path.read_text().splitlines() if line.strip()]
    by_acc = {r["accession"]: r for r in rows}
    if len(by_acc) != len(rows):
        problems.append("duplicate accessions in index")

    # 2. re-decode every profile with struct.iter_unpack and compare
    seen = 0
    total_values = 0
    total_sent = 0
    order = []
    for vol in vols:
        base = extracted / f"Cdd_NCBI.{vol}"
        rps = Path(f"{base}.rps").read_bytes()
        nseq, hoff, slen = v_pin(Path(f"{base}.pin").read_bytes())
        phr = Path(f"{base}.phr").read_bytes()
        auxtok = Path(f"{base}.aux").read_text().split()[8::2]
        magic, nprof = struct.unpack("<ii", rps[:8])
        if magic != RPS_MAGIC_28 or nprof != nseq or nprof != len(auxtok):
            problems.append(f"volume {vol}: header mismatch")
            continue
        offs = struct.unpack(f"<{nprof + 1}i", rps[8:8 + 4 * (nprof + 1)])
        hdr = 8 + 4 * (nprof + 1)
        for i in range(nprof):
            blob = phr[hoff[i]:hoff[i + 1]]
            ma, mi = V_ACC.search(blob), V_ID.search(blob)
            if not ma or not mi:
                problems.append(f"volume {vol} profile {i}: defline unreadable")
                continue
            acc = ma.group(1).decode()
            n = mi.group(1)[0]
            pid = int.from_bytes(blob[mi.end():mi.end() + n], "big", signed=True)
            ncol = offs[i + 1] - offs[i]
            L = ncol - 1
            if not (L == slen[i] == int(auxtok[i])):
                problems.append(f"{acc}: length mismatch")
            if acc in cddid and (cddid[acc][0] != pid or cddid[acc][2] != L):
                problems.append(f"{acc}: cddid mismatch")
            cols = list(struct.iter_unpack("<28i", rps[hdr + offs[i] * 112:hdr + offs[i + 1] * 112]))
            if cols[-1] != (DELIMITER_VALUE,) * ROWS:
                problems.append(f"{acc}: missing delimiter column")
            flat = [v for c in cols[:-1] for v in c]
            if min(flat) < -32768 or max(flat) > 32767:
                problems.append(f"{acc}: out of int16 range")
                continue
            expected = struct.pack(f"<{len(flat)}h", *flat)
            row = by_acc.get(acc)
            if row is None:
                problems.append(f"{acc}: not in index")
                continue
            order.append(acc)
            path = data_root / row["sample_path"]
            got = path.read_bytes()
            if got != expected:
                problems.append(f"{acc}: sample bytes differ from re-decode")
            if (row["value_count"] != len(flat) or row["sample_size_bytes"] != 2 * len(flat)
                    or row["pssm_id"] != pid or row["shape"] != [L, ROWS]
                    or row["min"] != min(flat) or row["max"] != max(flat)
                    or row["sha256"] != hashlib.sha256(got).hexdigest()
                    or row["numeric_kind"] != "int" or row["bit_width"] != 16
                    or row["endianness"] != "little" or row["element_size_bytes"] != 2
                    or row["dataset_id"] != DATASET_ID or row["series_id"] != SERIES_ID):
                problems.append(f"{acc}: index row inconsistent")
            sent = flat.count(SENTINEL_VALUE)
            if row["sentinel_count"] != sent:
                problems.append(f"{acc}: sentinel count mismatch")
            nonsent = {v for v in flat if v != SENTINEL_VALUE}
            if len(nonsent) < 2:
                problems.append(f"{acc}: degenerate (constant apart from sentinels)")
            total_values += len(flat)
            total_sent += sent
            seen += 1
            if seen % 5000 == 0:
                log(f"verify: profiles checked={seen}")
            if len(problems) > 50:
                break
    if order != [r["accession"] for r in rows]:
        problems.append("index order differs from stored RPS order")
    if seen != len(rows):
        problems.append(f"re-decoded {seen} profiles, index has {len(rows)}")

    # 3. sample directory has nothing extra
    series_dir = Path(args.samples_dir) / SERIES_ID
    on_disk = sorted(p.name for p in series_dir.iterdir())
    if on_disk != sorted(Path(r["sample_path"]).name for r in rows):
        problems.append("sample directory content differs from index")

    # 4. totals, floors, stats and manifest
    counts = sorted(r["value_count"] for r in rows)
    median = statistics.median(counts) if counts else 0
    share = total_sent / total_values if total_values else 1.0
    if total_values < 10_000 or median < 1000:
        problems.append(f"below floor: values={total_values} median={median}")
    if 2 * total_values > 1_000_000_000:
        problems.append("primary bytes above 1 GB cap")
    if share >= MAX_SENTINEL_SHARE:
        problems.append(f"sentinel share {share:.3f} >= 0.80")
    if len({r["sha256"] for r in rows}) < len(rows) * 0.99:
        problems.append("too many byte-identical samples")
    if stats["sample_count"] != len(rows) or stats["total_values"] != total_values:
        problems.append("stats totals differ from realized output")
    manifest = tomllib.loads(Path(args.manifest).read_text())
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        problems.append("manifest series missing")
    else:
        s = series[0]
        if s["sample_count"] != len(rows) or s["total_size_bytes"] != 2 * total_values:
            problems.append(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
                            f"!= realized {len(rows)}/{2 * total_values}")
    log(json.dumps({"profiles": seen, "values": total_values, "bytes": 2 * total_values,
                    "median_values": median, "sentinel_share": round(share, 6)}))
    if problems:
        for p in problems[:50]:
            log(f"FAIL: {p}")
        raise SystemExit(f"verify failed with {len(problems)} problem(s)")
    log("verify: OK")


# --------------------------------------------------------------------------
# selftest on a synthetic RPS database
# --------------------------------------------------------------------------

def _ber_len(n: int) -> bytes:
    if n < 0x80:
        return bytes([n])
    b = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(b)]) + b


def _defline(acc: str, pid: int, desc: str) -> bytes:
    title = f"{acc}, {desc}".encode()
    pidb = pid.to_bytes(3, "big", signed=True)
    return (b"\x30\x80\x30\x80\xa0\x80\x1a" + _ber_len(len(title)) + title + b"\x00\x00"
            + b"\xa1\x80\x30\x80\xaa\x80\x30\x80\xa0\x80\x1a\x03CDD\x00\x00\xa1\x80\xa0\x80\x02"
            + bytes([len(pidb)]) + pidb + b"\x00" * 12 + b"\xa2\x80\x02\x01\x02\x00\x00\x00\x00\x00\x00")


def _pin(vol: int, lengths: list[int], hoff: list[int]) -> bytes:
    def s(b: bytes) -> bytes:
        return struct.pack(">i", len(b)) + b
    out = struct.pack(">iii", 5, 1, vol) + s(b"CDD_NCBI.synthetic") + s(f"Cdd_NCBI.{vol:02d}.pdb".encode())
    out += s(b"Jan 1, 2026  1:00 AM\0\0\0\0")
    soff = [1]
    for L in lengths:
        soff.append(soff[-1] + L + 1)
    out += struct.pack(">i", len(lengths)) + struct.pack("<q", sum(lengths)) + struct.pack(">i", max(lengths))
    out += struct.pack(f">{len(hoff)}i", *hoff) + struct.pack(f">{len(soff)}i", *soff)
    return out


def selftest(_args: argparse.Namespace) -> None:
    import random
    rng = random.Random(1234)
    work = Path(tempfile.mkdtemp(prefix="cdd_rps_selftest_"))
    try:
        data_root = work / "data"
        dl = data_root / "downloads" / DATASET_ID
        dl.mkdir(parents=True)
        (dl / "cdd.info").write_text(f"{EXPECTED_RELEASE}\n{EXPECTED_INFO_LINE}\n")
        cddid_lines = []
        expected: dict[str, bytes] = {}
        srcdir = work / "src"
        srcdir.mkdir()
        k = 0
        for vol, nprof in ((0, 3), (1, 2)):
            lengths, payload_cols, hdrs, hoff = [], [], b"", [0]
            for _ in range(nprof):
                k += 1
                acc, pid = f"cd{k:05d}", 237974 + k
                L = rng.randint(100, 200)
                lengths.append(L)
                kept = []
                for _c in range(L):
                    col = [rng.randint(-900, 1200) for _ in range(ROWS)]
                    for slot in (0, 2, 23, 24, 26, 27):
                        col[slot] = SENTINEL_VALUE
                    col[21], col[25] = -100, -400
                    kept.extend(col)
                payload_cols.extend(kept + [DELIMITER_VALUE] * ROWS)
                expected[acc] = struct.pack(f"<{len(kept)}h", *kept)
                d = _defline(acc, pid, "synthetic domain " + "x" * rng.randint(10, 300))
                hdrs += d
                hoff.append(len(hdrs))
                cddid_lines.append(f"{pid}\t{acc}\tSYN{k}\tsynthetic\t{L}")
            offs = [0]
            for L in lengths:
                offs.append(offs[-1] + L + 1)
            rps = struct.pack("<ii", RPS_MAGIC_28, nprof) + struct.pack(f"<{nprof + 1}i", *offs)
            rps += struct.pack(f"<{len(payload_cols)}i", *payload_cols)
            aux = "BLOSUM62\n11\n1\n0.000000e+00\n0.000000e+00\n0\n0\n100.000000\n"
            aux += "".join(f"{L}\n6.4e-02\n" for L in lengths)
            b = srcdir / f"Cdd_NCBI.{vol:02d}"
            Path(f"{b}.aux").write_text(aux)
            Path(f"{b}.freq").write_bytes(b"\0" * 64)
            Path(f"{b}.rps").write_bytes(rps)
            Path(f"{b}.pin").write_bytes(_pin(vol, lengths, hoff))
            Path(f"{b}.phr").write_bytes(hdrs)
        cddid_lines.append("214330\tCHL00001\trpoB\tRNA polymerase beta subunit\t1070")
        with gzip.open(dl / "cddid.tbl.gz", "wt") as fh:
            fh.write("\n".join(cddid_lines) + "\n")
        with tarfile.open(dl / "Cdd_NCBI_LE.tar.gz", "w:gz") as tf:
            for p in sorted(srcdir.iterdir()):
                tf.add(p, arcname=p.name)
        total_vals = sum(len(v) // 2 for v in expected.values())
        manifest = work / "manifest.toml"
        manifest.write_text(f'[[series]]\nid = "{SERIES_ID}"\nsample_count = {len(expected)}\n'
                            f'total_size_bytes = {2 * total_vals}\n')
        ns = argparse.Namespace(
            data_root=str(data_root), downloads=str(dl),
            extracted=str(data_root / "extracted" / DATASET_ID),
            samples_dir=str(data_root / "samples" / DATASET_ID),
            index=str(data_root / "index" / DATASET_ID / "samples.jsonl"),
            stats=str(data_root / "filtered" / DATASET_ID / "ingest_stats.json"),
            manifest=str(manifest))
        build(ns)
        for acc, payload in expected.items():
            got = (data_root / "samples" / DATASET_ID / SERIES_ID / f"{acc}.i16le").read_bytes()
            assert got == payload, acc
        verify(ns)
        # negative test: an out-of-range value must abort the build
        rps_path = srcdir / "Cdd_NCBI.01.rps"
        raw = bytearray(rps_path.read_bytes())
        struct.pack_into("<i", raw, 8 + 4 * 3 + 4 * 5, 40000)
        rps_path.write_bytes(bytes(raw))
        with tarfile.open(dl / "Cdd_NCBI_LE.tar.gz", "w:gz") as tf:
            for p in sorted(srcdir.iterdir()):
                tf.add(p, arcname=p.name)
        try:
            build(ns)
        except SystemExit as exc:
            assert "outside int16" in str(exc), exc
        else:
            raise AssertionError("out-of-range value was not rejected")
        log("selftest: OK")
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        for opt in ("--data-root", "--downloads", "--extracted", "--samples-dir", "--index", "--stats"):
            p.add_argument(opt, required=True)
        p.add_argument("--manifest", required=(name == "verify"))
    sub.add_parser("selftest")
    args = ap.parse_args()
    {"build": build, "verify": verify, "selftest": selftest}[args.cmd](args)


if __name__ == "__main__":
    main()
