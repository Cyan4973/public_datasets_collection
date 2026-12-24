#!/usr/bin/env python3
"""Independent verifier for igs_antex_igs20_receiver_robot_pcv_centimm_i16.

Does NOT import the build parser. Re-derives every sample from the local
igs20 ANTEX file with a regex/token-based parser and decimal.Decimal
conversion, applies the same selection (receiver entry, METH ROBOT, DAZI 5,
ZEN 0/90/5), the same intra-entry duplicate-block policy (a 1387-value
frequency block repeating an earlier block of the same entry is dropped, its
code joins that block's frequency group) and then the exact-duplicate-entry
policy, and checks the emitted samples byte-exactly, the index fields
(including frequency_groups), manifest totals, no repeated block within a
sample, no byte-identical samples, non-degeneracy, and the calibrating agency
(columns 21-40 of METH / BY / # / DATE) per sample and in total.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import re
import struct
import sys
import tomllib
from decimal import Decimal
from pathlib import Path

DATASET_ID = "igs_antex_igs20_receiver_robot_pcv_centimm_i16"
SERIES_ID = "receiver_robot_pcv_centimm_i16"
ENTRY_RE = re.compile(r"^ *START OF ANTENNA *\n(.*?)^ *END OF ANTENNA *$", re.M | re.S)
FREQ_RE = re.compile(r"^ {3}(\w\d\d) +START OF FREQUENCY *\n(.*?)^ {3}(\w\d\d) +END OF FREQUENCY *$", re.M | re.S)
CENT = Decimal(100)
# calibrating agency (METH / BY / # / DATE columns 21-40) over kept entries
EXPECTED_AGENCIES = {"Geo++ GmbH": 315, "Geoscience Australia": 8, "IfE, Univ. Hannover": 7,
                     "SenStadt Berlin": 2, "NGS": 1}


def fail(msg: str) -> None:
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    sys.exit(1)


def rec(block: str, lab: str) -> str:
    hits = [ln for ln in block.split("\n") if ln.endswith(lab) or ln.rstrip().endswith(lab)]
    hits = [ln for ln in hits if ln[60:].strip() == lab]
    if len(hits) != 1:
        fail(f"record {lab!r} occurs {len(hits)} times")
    return hits[0]


def centi(tok: str) -> int:
    d = Decimal(tok)
    v = d * CENT
    if v != v.to_integral_value() or "." not in tok or len(tok.split(".")[1]) != 2:
        fail(f"value {tok!r} is not on the exact 0.01 lattice")
    return int(v)


def rederive(text: str) -> tuple[list[dict], int]:
    text = text.replace("\r\n", "\n")
    first = text.split("\n", 1)[0]
    if first[60:].strip() != "ANTEX VERSION / SYST" or first.split()[0] != "1.4":
        fail("not an ANTEX 1.4 file")
    head = text.split("END OF HEADER", 1)[0]
    if not any(ln[60:].strip() == "PCV TYPE / REFANT" and ln.startswith("A") for ln in head.split("\n")):
        fail("PCV TYPE is not absolute")
    blocks = ENTRY_RE.findall(text)
    if len(blocks) != text.count("START OF ANTENNA"):
        fail("antenna block count mismatch")
    out: list[dict] = []
    for ordinal, blk in enumerate(blocks, start=1):
        tline = rec(blk, "TYPE / SERIAL NO")
        if tline[20:60].strip():
            continue  # satellite or serial-specific entry
        mline = rec(blk, "METH / BY / # / DATE")
        if mline.split()[0] != "ROBOT":
            continue
        agency = mline[20:40].strip()
        if Decimal(rec(blk, "DAZI").split()[0]) != Decimal("5"):
            continue
        z = [Decimal(t) for t in rec(blk, "ZEN1 / ZEN2 / DZEN").split()[:3]]
        if z != [Decimal(0), Decimal(90), Decimal(5)]:
            continue
        nfreq = int(rec(blk, "# OF FREQUENCIES").split()[0])
        freqs = FREQ_RE.findall(blk)
        if len(freqs) != nfreq:
            fail(f"entry {ordinal}: {len(freqs)} frequency blocks, header says {nfreq}")
        vals: list[int] = []
        codes = []
        for code, body, code2 in freqs:
            if code != code2:
                fail(f"entry {ordinal}: frequency {code} closed as {code2}")
            codes.append(code)
            lines = [ln for ln in body.split("\n") if ln.strip()]
            if lines[0][60:].strip() != "NORTH / EAST / UP" or lines[1].split()[0] != "NOAZI":
                fail(f"entry {ordinal} {code}: missing NEU/NOAZI")
            rows = lines[2:]
            if len(rows) != 73:
                fail(f"entry {ordinal} {code}: {len(rows)} azimuth rows")
            for k, row in enumerate(rows):
                toks = row.split()
                if len(toks) != 20 or Decimal(toks[0]) != Decimal(5 * k):
                    fail(f"entry {ordinal} {code}: bad azimuth row {k}: {row!r}")
                vals.extend(centi(t) for t in toks[1:])
        tparts = tline[:20]
        out.append({"ordinal": ordinal, "type": tparts[:16].rstrip(), "radome": tparts[16:20].strip(),
                    "agency": agency, "freqs": codes, "values": vals})
    return out, len(blocks)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo-root", required=True, type=Path)
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--atx", required=True, type=Path)
    ap.add_argument("--manifest", required=True, type=Path)
    a = ap.parse_args()
    base = a.repo_root / a.data_dir
    text = gzip.decompress(a.atx.read_bytes()).decode("ascii")
    entries, n_blocks = rederive(text)

    dropped_blocks_all = 0
    for e in entries:
        # independent block de-duplication: group codes by block bytes
        raw = struct.pack(f"<{len(e['values'])}h", *e["values"])
        order: list[bytes] = []
        groups: dict[bytes, list[str]] = {}
        for b, code in enumerate(e["freqs"]):
            chunk = raw[b * 2774:(b + 1) * 2774]
            if chunk not in groups:
                order.append(chunk)
                groups[chunk] = []
            groups[chunk].append(code)
        dropped_blocks_all += len(e["freqs"]) - len(order)
        e["groups"] = [groups[c] for c in order]
        e["values"] = list(struct.unpack(f"<{len(order) * 1387}h", b"".join(order)))

    kept: list[dict] = []
    seen: set[str] = set()
    for e in entries:
        payload = struct.pack(f"<{len(e['values'])}h", *e["values"])
        h = hashlib.sha256(payload).hexdigest()
        if h in seen:
            continue
        seen.add(h)
        e["payload"], e["sha256"] = payload, h
        kept.append(e)
    kept_blocks = sum(len(e["groups"]) for e in kept)
    dropped_kept = sum(len(e["freqs"]) - len(e["groups"]) for e in kept)
    print(f"rederived entries_total={n_blocks} selected={len(entries)} duplicates={len(entries) - len(kept)} "
          f"kept={len(kept)} kept_blocks={kept_blocks} dropped_duplicate_blocks={dropped_kept} "
          f"(all selected: {dropped_blocks_all})")

    idx_path = base / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(ln) for ln in idx_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    if len(rows) != len(kept):
        fail(f"index has {len(rows)} rows, re-derivation keeps {len(kept)}")
    sdir = base / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sdir.iterdir())
    if len(on_disk) != len(kept):
        fail(f"{len(on_disk)} files in sample dir, expected {len(kept)}")

    total_bytes = 0
    total_values = 0
    sizes = []
    for e, r in zip(kept, rows):
        for k, want in [("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "int"),
                        ("bit_width", 16), ("endianness", "little"), ("element_size_bytes", 2)]:
            if r.get(k) != want:
                fail(f"index {k}={r.get(k)!r} for {r.get('sample_path')}")
        if r["source_entry_ordinal"] != e["ordinal"] or r["antenna_type"] != e["type"] or r["radome"] != e["radome"]:
            fail(f"index identity mismatch at ordinal {e['ordinal']}")
        if r.get("calibration_agency") != e["agency"]:
            fail(f"calibration_agency {r.get('calibration_agency')!r} != {e['agency']!r} at ordinal {e['ordinal']}")
        if r["frequencies"] != e["freqs"]:
            fail(f"frequency list mismatch at ordinal {e['ordinal']}")
        if r.get("frequency_groups") != e["groups"]:
            fail(f"frequency_groups mismatch at ordinal {e['ordinal']}")
        if sorted(c for g in e["groups"] for c in g) != sorted(e["freqs"]):
            fail(f"frequency_groups do not partition frequencies at ordinal {e['ordinal']}")
        if r.get("shape") != [len(e["groups"]), 73, 19]:
            fail(f"shape mismatch at ordinal {e['ordinal']}")
        p = base / r["sample_path"]
        data = p.read_bytes()
        if data != e["payload"]:
            fail(f"byte mismatch for {r['sample_path']}")
        n = len(e["values"])
        if r["value_count"] != n or r["sample_size_bytes"] != 2 * n or n != len(e["groups"]) * 1387:
            fail(f"size fields wrong for {r['sample_path']}")
        if r["sha256"] != e["sha256"]:
            fail(f"sha256 mismatch for {r['sample_path']}")
        stored = struct.unpack(f"<{n}h", data)
        if r["min"] != min(stored) or r["max"] != max(stored):
            fail(f"min/max mismatch for {r['sample_path']}")
        distinct = len(set(stored))
        if distinct < 50 or max(stored) - min(stored) < 100:
            fail(f"degenerate sample {r['sample_path']}: distinct={distinct} range={max(stored) - min(stored)}")
        # every block must itself vary (no all-zero placeholder grids) and no
        # two blocks of a sample may be identical
        blocks_seen: set[bytes] = set()
        for b in range(len(e["groups"])):
            blk = stored[b * 1387:(b + 1) * 1387]
            if max(blk) == min(blk):
                fail(f"constant frequency block {e['groups'][b]} in {r['sample_path']}")
            bb = data[b * 2774:(b + 1) * 2774]
            if bb in blocks_seen:
                fail(f"repeated block {e['groups'][b]} in {r['sample_path']}")
            blocks_seen.add(bb)
        total_bytes += len(data)
        total_values += n
        sizes.append(n)
    agencies: dict[str, int] = {}
    for e in kept:
        agencies[e["agency"]] = agencies.get(e["agency"], 0) + 1
    if agencies != EXPECTED_AGENCIES:
        fail(f"calibrating-agency totals {agencies} != {EXPECTED_AGENCIES}")
    print("agencies " + ", ".join(f"{k}={v}" for k, v in sorted(agencies.items(), key=lambda kv: -kv[1])))
    file_hashes = [hashlib.sha256((sdir / f).read_bytes()).hexdigest() for f in on_disk]
    if len(set(file_hashes)) != len(file_hashes):
        fail("two sample files are byte-identical")
    sizes.sort()
    median = sizes[len(sizes) // 2]

    man = tomllib.loads(a.manifest.read_text(encoding="utf-8"))
    prim = [s for s in man["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != SERIES_ID:
        fail("manifest must declare exactly one primary series")
    if prim[0]["sample_count"] != len(kept) or prim[0]["total_size_bytes"] != total_bytes:
        fail(f"manifest totals {prim[0]['sample_count']}/{prim[0]['total_size_bytes']} != realized {len(kept)}/{total_bytes}")
    if total_values < 10000 or median < 1000:
        fail("below acceptance floor")
    print(f"verify_ok samples={len(kept)} blocks={kept_blocks} values={total_values} bytes={total_bytes} median_values={median}")


if __name__ == "__main__":
    main()
