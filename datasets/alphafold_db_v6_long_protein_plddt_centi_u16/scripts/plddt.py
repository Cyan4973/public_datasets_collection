#!/usr/bin/env python3
"""AlphaFold DB v6 per-residue pLDDT confidence documents -> uint16 centi-pLDDT.

Subcommands
  pending   list accessions not yet resolved locally (neither stored nor absent)
  ingest    fold one curl batch status file into the local store
  finalize  re-validate the whole store, write realized pins, enforce recipe pins
  build     emit one little-endian uint16 sample per protein + samples.jsonl
  verify    independent re-derivation (Decimal parsing) and byte comparison

Pure standard library. Network I/O is done by download.sh with curl.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import struct
import sys
from decimal import Decimal
from pathlib import Path

DATASET_ID = "alphafold_db_v6_long_protein_plddt_centi_u16"
SERIES_ID = "alphafold_plddt_centi_u16"
URL_TEMPLATE = "https://alphafold.ebi.ac.uk/files/AF-{acc}-F1-confidence_v6.json"
MIN_LEN = 1000
MAX_LEN = 2700
EXPECTED_KEYS = {"residueNumber", "confidenceScore", "confidenceCategory"}


def fail(message: str) -> None:
    print(f"ERROR: {message}", file=sys.stderr)
    sys.exit(1)


def json_name(acc: str) -> str:
    return f"AF-{acc}-F1-confidence_v6.json"


def sample_name(acc: str) -> str:
    return f"AF-{acc}-F1_plddt_centi.bin"


def read_accessions(path: Path) -> list[dict]:
    rows = []
    header = None
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#"):
            continue
        parts = line.split("\t")
        if header is None:
            header = parts
            if header != ["accession", "length", "organism_id", "sequence_version", "date_sequence_modified"]:
                fail(f"unexpected accessions header {header}")
            continue
        row = dict(zip(header, parts))
        row["length"] = int(row["length"])
        if not (MIN_LEN <= row["length"] <= MAX_LEN):
            fail(f"accession {row['accession']} length {row['length']} outside window")
        rows.append(row)
    accs = [r["accession"] for r in rows]
    if len(set(accs)) != len(accs):
        fail("duplicate accessions in accessions.tsv")
    if accs != sorted(accs):
        fail("accessions.tsv not sorted")
    return rows


def category_for(score: float) -> str:
    if score < 50.0:
        return "D"
    if score < 70.0:
        return "L"
    if score < 90.0:
        return "M"
    return "H"


def validate_document(raw: bytes, label: str) -> tuple[list[int], int]:
    """Semantic validation shared by download and build. Returns (centi values, fp16_misfits)."""
    try:
        doc = json.loads(raw)
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"{label}: invalid JSON ({exc})")
    if isinstance(doc, list) and len(doc) == 1:
        doc = doc[0]
    if not isinstance(doc, dict) or set(doc.keys()) != EXPECTED_KEYS:
        raise ValueError(f"{label}: unexpected envelope keys {sorted(doc) if isinstance(doc, dict) else type(doc)}")
    numbers = doc["residueNumber"]
    scores = doc["confidenceScore"]
    cats = doc["confidenceCategory"]
    if not (isinstance(numbers, list) and isinstance(scores, list) and isinstance(cats, list)):
        raise ValueError(f"{label}: arrays missing")
    n = len(scores)
    if n == 0 or len(numbers) != n or len(cats) != n:
        raise ValueError(f"{label}: length mismatch residueNumber={len(numbers)} score={n} category={len(cats)}")
    if numbers != list(range(1, n + 1)):
        raise ValueError(f"{label}: residueNumber is not 1..{n}")
    centi = []
    misfits = 0
    for i, (s, c) in enumerate(zip(scores, cats)):
        if isinstance(s, bool) or not isinstance(s, (int, float)) or not math.isfinite(s):
            raise ValueError(f"{label}: residue {i + 1} non-numeric score {s!r}")
        if not (0.0 <= s <= 100.0):
            raise ValueError(f"{label}: residue {i + 1} score {s} outside 0..100")
        scaled = s * 100.0
        k = round(scaled)
        if abs(scaled - k) > 1e-6:
            raise ValueError(f"{label}: residue {i + 1} score {s} not on the 0.01 lattice")
        if c != category_for(s):
            raise ValueError(f"{label}: residue {i + 1} category {c!r} inconsistent with score {s}")
        if not fp16_consistent(s):
            misfits += 1
        centi.append(k)
    return centi, misfits


def fp16_consistent(x: float) -> bool:
    """True if some IEEE binary16 value rounds (to 2 decimals) to x."""
    try:
        h = struct.unpack("<e", struct.pack("<e", x))[0]
    except OverflowError:
        return False
    if h == 0.0:
        return abs(x) <= 0.005 + 1e-9
    step = 2.0 ** (math.frexp(h)[1] - 11)
    return any(abs(c - x) <= 0.005 + 1e-9 for c in (h - step, h, h + step))


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def store_paths(download_dir: Path) -> tuple[Path, Path]:
    return download_dir / "json", download_dir / "absent.tsv"


def read_absent(path: Path) -> set[str]:
    if not path.exists():
        return set()
    return {line.split("\t")[0] for line in path.read_text().splitlines() if line and not line.startswith("accession")}


# ---------------------------------------------------------------- download side

def cmd_pending(args: argparse.Namespace) -> None:
    rows = read_accessions(Path(args.accessions))
    json_dir, absent_path = store_paths(Path(args.download_dir))
    absent = read_absent(absent_path)
    for row in rows:
        acc = row["accession"]
        if acc in absent or (json_dir / json_name(acc)).exists():
            continue
        print(acc)


def cmd_ingest(args: argparse.Namespace) -> None:
    download_dir = Path(args.download_dir)
    json_dir, absent_path = store_paths(download_dir)
    part_dir = download_dir / "parts"
    json_dir.mkdir(parents=True, exist_ok=True)
    ok = absent = retry = 0
    new_absent = []
    for line in Path(args.status).read_text().splitlines():
        if not line.strip():
            continue
        code, url, _size = line.split("\t")
        acc = url.rsplit("/", 1)[1][len("AF-"):-len("-F1-confidence_v6.json")]
        if url != URL_TEMPLATE.format(acc=acc):
            fail(f"unexpected url in status: {url}")
        part = part_dir / (json_name(acc) + ".part")
        if code == "200":
            raw = part.read_bytes()
            try:
                validate_document(raw, acc)
            except ValueError as exc:
                # A 200 response that is not a valid confidence document is a
                # semantic failure; drop it so the next pass refetches it, and
                # let finalize fail if it never becomes valid.
                print(f"INVALID {exc}", file=sys.stderr)
                part.unlink()
                retry += 1
                continue
            os.replace(part, json_dir / json_name(acc))
            ok += 1
        elif code == "404":
            if part.exists():
                part.unlink()
            new_absent.append(acc)
            absent += 1
        else:
            if part.exists():
                part.unlink()
            retry += 1
    if new_absent:
        exists = absent_path.exists()
        with absent_path.open("a", encoding="utf-8") as fh:
            if not exists:
                fh.write("accession\thttp_status\n")
            for acc in new_absent:
                fh.write(f"{acc}\t404\n")
    print(f"ingest ok={ok} absent404={absent} retry={retry}")


def cmd_finalize(args: argparse.Namespace) -> None:
    rows = read_accessions(Path(args.accessions))
    download_dir = Path(args.download_dir)
    json_dir, absent_path = store_paths(download_dir)
    absent = read_absent(absent_path)
    wanted = {r["accession"] for r in rows}
    present_files = {p.name for p in json_dir.glob("*.json")} if json_dir.exists() else set()
    extra = present_files - {json_name(a) for a in wanted}
    if extra:
        fail(f"{len(extra)} unexpected files in store, e.g. {sorted(extra)[:3]}")
    lines = ["accession\tstatus\tbytes\tsha256\tresidues"]
    unresolved = []
    n_present = n_absent = total_bytes = 0
    for row in rows:
        acc = row["accession"]
        path = json_dir / json_name(acc)
        if path.exists():
            if acc in absent:
                fail(f"{acc} both stored and recorded absent")
            raw = path.read_bytes()
            try:
                centi, _ = validate_document(raw, acc)
            except ValueError as exc:
                fail(str(exc))
            lines.append(f"{acc}\tpresent\t{len(raw)}\t{sha256_bytes(raw)}\t{len(centi)}")
            n_present += 1
            total_bytes += len(raw)
        elif acc in absent:
            lines.append(f"{acc}\tabsent_404\t0\t-\t0")
            n_absent += 1
        else:
            unresolved.append(acc)
    if unresolved:
        fail(f"{len(unresolved)} accessions unresolved after retries, e.g. {unresolved[:5]}")
    realized = download_dir / "realized_pins.tsv"
    realized.write_text("\n".join(lines) + "\n", encoding="utf-8")
    pins = Path(args.pins)
    if pins.exists():
        if pins.read_text(encoding="utf-8") != realized.read_text(encoding="utf-8"):
            want = pins.read_text(encoding="utf-8").splitlines()
            have = realized.read_text(encoding="utf-8").splitlines()
            diff = [a for a, b in zip(want, have) if a != b][:5]
            fail(f"realized store differs from pinned {pins.name}: first diffs {diff} (rows {len(want)} vs {len(have)})")
        print(f"pins match {pins.name}")
    else:
        print(f"no recipe pins file yet; realized pins written to {realized}")
    if n_present < 1000:
        fail(f"only {n_present} documents present; source looks broken")
    print(f"finalize present={n_present} absent404={n_absent} json_bytes={total_bytes} "
          f"realized_pins_sha256={sha256_bytes(realized.read_bytes())}")


# ---------------------------------------------------------------- build side

def load_pins(path: Path) -> dict[str, dict]:
    out = {}
    lines = path.read_text(encoding="utf-8").splitlines()
    if not lines or lines[0] != "accession\tstatus\tbytes\tsha256\tresidues":
        fail(f"bad pins header in {path}")
    for line in lines[1:]:
        acc, status, nbytes, sha, residues = line.split("\t")
        out[acc] = {"status": status, "bytes": int(nbytes), "sha256": sha, "residues": int(residues)}
    return out


def cmd_build(args: argparse.Namespace) -> None:
    rows = read_accessions(Path(args.accessions))
    download_dir = Path(args.download_dir)
    data_root = Path(args.data_root).resolve()
    json_dir, _ = store_paths(download_dir)
    pins_path = Path(args.pins) if Path(args.pins).exists() else download_dir / "realized_pins.tsv"
    pins = load_pins(pins_path)
    if set(pins) != {r["accession"] for r in rows}:
        fail("pins do not cover accessions.tsv exactly")
    out_dir = Path(args.samples_dir) / SERIES_ID
    out_dir.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*.bin"):
        stale.unlink()
    index_rows = []
    excluded_length = []
    n_absent = 0
    total_values = total_bytes = fp16_misfits = 0
    histogram_frac = {}
    agg = hashlib.sha256()
    for row in rows:
        acc = row["accession"]
        pin = pins[acc]
        if pin["status"] == "absent_404":
            n_absent += 1
            continue
        raw = (json_dir / json_name(acc)).read_bytes()
        if len(raw) != pin["bytes"] or sha256_bytes(raw) != pin["sha256"]:
            fail(f"{acc}: local JSON differs from pin")
        centi, misfits = validate_document(raw, acc)
        if len(centi) != row["length"]:
            excluded_length.append((acc, row["length"], len(centi)))
            continue
        if len(set(centi)) < 2:
            fail(f"{acc}: constant profile")
        fp16_misfits += misfits
        payload = struct.pack(f"<{len(centi)}H", *centi)
        path = out_dir / sample_name(acc)
        path.write_bytes(payload)
        digest = sha256_bytes(payload)
        agg.update(digest.encode())
        for v in centi:
            histogram_frac[v % 100] = histogram_frac.get(v % 100, 0) + 1
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(path.resolve().relative_to(data_root)),
            "numeric_kind": "uint",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(payload),
            "value_count": len(centi),
            "min": min(centi),
            "max": max(centi),
            "sha256": digest,
            "uniprot_accession": acc,
            "afdb_entry": f"AF-{acc}-F1",
            "afdb_version": 6,
            "organism_id": int(row["organism_id"]),
            "source_url": URL_TEMPLATE.format(acc=acc),
            "source_sha256": pin["sha256"],
        })
        total_values += len(centi)
        total_bytes += len(payload)
    if len(index_rows) < 1000:
        fail(f"only {len(index_rows)} samples built")
    index_path = Path(args.index)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = index_path.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True, separators=(",", ":")) + "\n")
    os.replace(tmp, index_path)
    lengths = sorted(r["value_count"] for r in index_rows)
    stats = {
        "dataset_id": DATASET_ID,
        "pins_file": str(pins_path.name),
        "accessions_listed": len(rows),
        "absent_404": n_absent,
        "excluded_length_mismatch": len(excluded_length),
        "excluded_length_mismatch_examples": excluded_length[:20],
        "sample_count": len(index_rows),
        "total_values": total_values,
        "total_size_bytes": total_bytes,
        "median_values": lengths[len(lengths) // 2],
        "min_values": lengths[0],
        "max_values": lengths[-1],
        "organisms": len({r["organism_id"] for r in index_rows}),
        "fp16_inconsistent_values": fp16_misfits,
        "distinct_centi_fractions": len(histogram_frac),
        "aggregate_sha256": agg.hexdigest(),
    }
    stats_path = Path(args.stats)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(stats, indent=2, sort_keys=True))


# ---------------------------------------------------------------- verify side

def decimal_centi(raw: bytes, label: str) -> list[int]:
    """Independent parse: exact decimal arithmetic, no float rounding."""
    doc = json.loads(raw.decode("utf-8"), parse_float=Decimal, parse_int=Decimal)
    if isinstance(doc, list):
        doc = doc[0]
    scores = doc["confidenceScore"]
    numbers = doc["residueNumber"]
    if len(numbers) != len(scores) or [int(x) for x in numbers] != list(range(1, len(scores) + 1)):
        fail(f"verify {label}: residue numbering broken")
    out = []
    for s in scores:
        scaled = s * 100
        if scaled != scaled.to_integral_value():
            fail(f"verify {label}: {s} not an exact 2-decimal value")
        k = int(scaled)
        if not 0 <= k <= 10000:
            fail(f"verify {label}: {s} outside 0..100")
        out.append(k)
    return out


def cmd_verify(args: argparse.Namespace) -> None:
    rows = read_accessions(Path(args.accessions))
    by_acc = {r["accession"]: r for r in rows}
    download_dir = Path(args.download_dir)
    data_root = Path(args.data_root).resolve()
    json_dir, _ = store_paths(download_dir)
    pins_path = Path(args.pins) if Path(args.pins).exists() else download_dir / "realized_pins.tsv"
    pins = load_pins(pins_path)
    index = [json.loads(line) for line in Path(args.index).read_text(encoding="utf-8").splitlines() if line]
    expected_accs = [
        a for a in sorted(pins)
        if pins[a]["status"] == "present" and pins[a]["residues"] == by_acc[a]["length"]
    ]
    if [r["uniprot_accession"] for r in index] != expected_accs:
        fail(f"index accessions differ from the expected set ({len(index)} vs {len(expected_accs)})")
    out_dir = Path(args.samples_dir) / SERIES_ID
    on_disk = {p.name for p in out_dir.glob("*")}
    if on_disk != {sample_name(a) for a in expected_accs}:
        fail("sample directory contents differ from expected set")
    total_values = total_bytes = 0
    global_min, global_max = 10**9, -1
    seen_digests = set()
    distinct_global = set()
    for r in index:
        acc = r["uniprot_accession"]
        for key, want in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "uint"),
                          ("bit_width", 16), ("endianness", "little"), ("element_size_bytes", 2)):
            if r.get(key) != want:
                fail(f"verify {acc}: index {key}={r.get(key)!r}")
        raw = (json_dir / json_name(acc)).read_bytes()
        if hashlib.sha256(raw).hexdigest() != pins[acc]["sha256"]:
            fail(f"verify {acc}: source hash differs from pin")
        centi = decimal_centi(raw, acc)
        if len(centi) != by_acc[acc]["length"]:
            fail(f"verify {acc}: length {len(centi)} != UniProt {by_acc[acc]['length']}")
        expected = struct.pack(f"<{len(centi)}H", *centi)
        sample_path = data_root / r["sample_path"]
        actual = sample_path.read_bytes()
        if actual != expected:
            fail(f"verify {acc}: sample bytes differ from independent re-derivation")
        if r["value_count"] != len(centi) or r["sample_size_bytes"] != len(actual):
            fail(f"verify {acc}: index sizes wrong")
        if r["min"] != min(centi) or r["max"] != max(centi) or r["sha256"] != hashlib.sha256(actual).hexdigest():
            fail(f"verify {acc}: index min/max/sha wrong")
        if len(set(centi)) < 2:
            fail(f"verify {acc}: constant sample")
        if r["sha256"] in seen_digests:
            fail(f"verify {acc}: duplicate sample payload")
        seen_digests.add(r["sha256"])
        distinct_global.update(centi)
        global_min = min(global_min, min(centi))
        global_max = max(global_max, max(centi))
        total_values += len(centi)
        total_bytes += len(actual)
    lengths = sorted(r["value_count"] for r in index)
    median = lengths[len(lengths) // 2]
    if median < 1000 or total_values < 10000:
        fail(f"below floor: median={median} total_values={total_values}")
    if len(distinct_global) < 500:
        fail(f"degenerate value alphabet: {len(distinct_global)} distinct values")
    manifest_text = Path(args.manifest).read_text(encoding="utf-8")
    want_count = f"sample_count = {len(index)}"
    want_bytes = f"total_size_bytes = {total_bytes}"
    if want_count not in manifest_text or want_bytes not in manifest_text:
        fail(f"manifest totals stale: realized {want_count}, {want_bytes}")
    print(json.dumps({
        "verified_samples": len(index),
        "total_values": total_values,
        "total_size_bytes": total_bytes,
        "median_values": median,
        "global_min_centi": global_min,
        "global_max_centi": global_max,
        "distinct_values": len(distinct_global),
        "pins_file": pins_path.name,
    }, indent=2))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    for name in ("pending", "ingest", "finalize", "build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--accessions", required=name != "ingest")
        p.add_argument("--download-dir", required=True)
        if name == "ingest":
            p.add_argument("--status", required=True)
        if name in ("finalize", "build", "verify"):
            p.add_argument("--pins", required=True)
        if name in ("build", "verify"):
            p.add_argument("--samples-dir", required=True)
            p.add_argument("--index", required=True)
            p.add_argument("--data-root", required=True)
        if name == "build":
            p.add_argument("--stats", required=True)
        if name == "verify":
            p.add_argument("--manifest", required=True)
    args = parser.parse_args()
    {"pending": cmd_pending, "ingest": cmd_ingest, "finalize": cmd_finalize,
     "build": cmd_build, "verify": cmd_verify}[args.cmd](args)


if __name__ == "__main__":
    main()
