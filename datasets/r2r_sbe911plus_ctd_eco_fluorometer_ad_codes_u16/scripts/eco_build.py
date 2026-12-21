#!/usr/bin/env python3
"""Build the ECO-AFL fluorometer A/D-code samples from the local R2R CTD bags.

For each pinned bag (sources.tsv order) the tar.gz is streamed twice without
extraction: pass 1 collects every .XMLCON by lower-cased file stem, pass 2
decodes every .hex cast (tar order) whose same-stem .XMLCON is an
unsuppressed SBE 911plus configuration carrying a WET Labs ECO-AFL/FL
voltage sensor. The sample is that channel's 12-bit A/D code for every scan,
in file order, as little-endian uint16.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import re
import sys
import tarfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sbe911_config  # noqa: E402

DATASET_ID = "r2r_sbe911plus_ctd_eco_fluorometer_ad_codes_u16"
SERIES_ID = "eco_afl_fluorometer_ad_code_u16"
MIN_SCANS = 1000
MAX_TOP_SHARE = 0.80
MIN_DISTINCT_CODES = 8
MAX_MALFORMED_SHARE = 0.01
TEST_NAME_RE = re.compile(r"test", re.IGNORECASE)
BPS_RE = re.compile(rb"^\* Number of Bytes Per Scan = (\d+)\s*$")
SAFE_RE = re.compile(r"[^A-Za-z0-9._-]+")
HEX_RE = re.compile(rb"[0-9A-Fa-f]+")


def stem_of(name: str) -> str:
    base = name.rsplit("/", 1)[-1]
    return base.rsplit(".", 1)[0].lower()


def read_sources(path: Path) -> list[dict[str, str]]:
    lines = path.read_text().splitlines()
    cols = lines[0].split("\t")
    return [dict(zip(cols, line.split("\t"))) for line in lines[1:] if line.strip()]


def decode_cast(data: bytes, cfg: dict) -> tuple[list[int] | None, dict]:
    """Return (codes, facts) or (None, facts with 'reason')."""
    lines = data.splitlines()
    if not lines or not lines[0].startswith(b"* Sea-Bird SBE 9 Data File:"):
        return None, {"reason": "not_sbe9_hex"}
    end = None
    header_bps = None
    for i, line in enumerate(lines):
        if line.rstrip() == b"*END*":
            end = i
            break
        m = BPS_RE.match(line.rstrip())
        if m:
            header_bps = int(m.group(1))
    if end is None:
        return None, {"reason": "no_END_marker"}
    if header_bps != cfg["bytes_per_scan"]:
        return None, {"reason": f"bytes_per_scan_header={header_bps}_xmlcon={cfg['bytes_per_scan']}"}
    width = 2 * header_bps
    off = cfg["byte_offset"]
    high = cfg["high_half"]
    codes: list[int] = []
    malformed = 0
    total = 0
    for line in lines[end + 1:]:
        line = line.strip()
        if not line:
            continue
        total += 1
        if len(line) != width or not HEX_RE.fullmatch(line):
            malformed += 1
            continue
        scan = bytes.fromhex(line.decode("ascii"))
        word = (scan[off] << 16) | (scan[off + 1] << 8) | scan[off + 2]
        code = (word >> 12) if high else (word & 0xFFF)
        assert 0 <= code <= 4095
        codes.append(code)
    facts = {"data_lines": total, "malformed_lines": malformed, "scans": len(codes)}
    if total == 0 or malformed > MAX_MALFORMED_SHARE * total:
        facts["reason"] = "malformed_lines_over_1pct"
        return None, facts
    if len(codes) < MIN_SCANS:
        facts["reason"] = "under_1000_scans"
        return None, facts
    counts = collections.Counter(codes)
    top = counts.most_common(1)[0][1]
    facts["top_share"] = round(top / len(codes), 4)
    facts["distinct_codes"] = len(counts)
    if top >= MAX_TOP_SHARE * len(codes):
        facts["reason"] = "one_value_80pct_or_more"
        return None, facts
    if len(counts) < MIN_DISTINCT_CODES:
        facts["reason"] = "under_8_distinct_codes"
        return None, facts
    return codes, facts


def build_bag(args: tuple[str, str, dict[str, str]]) -> tuple[list[dict], list[list[str]]]:
    bag_dir, out_dir, src = args
    cruise, fileset = src["cruise_id"], src["fileset_id"]
    path = Path(bag_dir) / f"{cruise}_{fileset}_ctd.tar.gz"
    xml: dict[str, bytes] = {}
    ambiguous: set[str] = set()
    with tarfile.open(path, mode="r|gz") as tf:
        for ti in tf:
            if ti.isfile() and ti.name.lower().endswith(".xmlcon"):
                body = tf.extractfile(ti).read()
                st = stem_of(ti.name)
                if st in xml and xml[st] != body:
                    ambiguous.add(st)
                xml[st] = body
    rows: list[dict] = []
    decisions: list[list[str]] = []
    with tarfile.open(path, mode="r|gz") as tf:
        for ti in tf:
            if not (ti.isfile() and ti.name.lower().endswith(".hex")):
                continue
            member = ti.name.split("/", 2)[2]
            st = stem_of(ti.name)

            def drop(reason: str, facts: dict | None = None) -> None:
                decisions.append([cruise, fileset, member, "drop", reason, json.dumps(facts or {}, sort_keys=True)])

            if TEST_NAME_RE.search(st):
                drop("test_cast_name")
                continue
            if st in ambiguous:
                drop("ambiguous_xmlcon_stem")
                continue
            if st not in xml:
                drop("no_same_stem_xmlcon")
                continue
            try:
                cfg = sbe911_config.parse_xmlcon(xml[st])
            except sbe911_config.ConfigError as exc:
                drop(f"xmlcon:{exc}")
                continue
            except Exception as exc:  # malformed XML
                drop(f"xmlcon_parse:{type(exc).__name__}")
                continue
            codes, facts = decode_cast(tf.extractfile(ti).read(), cfg)
            if codes is None:
                drop(facts.pop("reason"), facts)
                continue
            cast = SAFE_RE.sub("_", member.split("/")[-1].rsplit(".", 1)[0])
            name = f"{cast}.u16" if cast.lower().startswith(cruise.lower()) else f"{cruise}_{cast}.u16"
            payload = b"".join(c.to_bytes(2, "little") for c in codes)
            (Path(out_dir) / name).write_bytes(payload)
            rows.append({
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
                "numeric_kind": "uint",
                "bit_width": 16,
                "endianness": "little",
                "element_size_bytes": 2,
                "sample_size_bytes": len(payload),
                "value_count": len(codes),
                "cruise_id": cruise,
                "fileset_id": fileset,
                "vessel": src["vessel"],
                "source_member": member,
                "voltage_channel": cfg["voltage_channel"],
                "eco_serial": cfg["eco_serial"],
                "bytes_per_scan": cfg["bytes_per_scan"],
                "malformed_lines": facts["malformed_lines"],
                "min": min(codes),
                "max": max(codes),
                "sha256": hashlib.sha256(payload).hexdigest(),
            })
            decisions.append([cruise, fileset, member, "keep", name, json.dumps(facts, sort_keys=True)])
    return rows, decisions


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bag-dir", type=Path, required=True)
    ap.add_argument("--sources", type=Path, required=True)
    ap.add_argument("--out-dir", type=Path, required=True)
    ap.add_argument("--index", type=Path, required=True)
    ap.add_argument("--decisions", type=Path, required=True)
    ap.add_argument("--jobs", type=int, default=4)
    a = ap.parse_args()
    srcs = read_sources(a.sources)
    a.out_dir.mkdir(parents=True, exist_ok=True)
    with ProcessPoolExecutor(max_workers=a.jobs) as ex:
        results = list(ex.map(build_bag, [(str(a.bag_dir), str(a.out_dir), s) for s in srcs]))
    seen = set()
    first_by_hash: dict[str, str] = {}
    n_rows = n_values = n_bytes = 0
    with a.index.open("w") as idx, a.decisions.open("w") as dec:
        dec.write("cruise_id\tfileset_id\tmember\tdecision\treason_or_sample\tfacts\n")
        for src, (rows, decisions) in zip(srcs, results):
            # Byte-identical re-saved copies of a cast (e.g. 'X (2).hex'): keep
            # the first in sources.tsv/tar order, drop later copies.
            unique = []
            for r in rows:
                if r["sha256"] in first_by_hash:
                    (a.out_dir / Path(r["sample_path"]).name).unlink()
                    for d in decisions:
                        if d[2] == r["source_member"] and d[3] == "keep":
                            d[3], d[4] = "drop", "duplicate_of:" + first_by_hash[r["sha256"]]
                    continue
                first_by_hash[r["sha256"]] = Path(r["sample_path"]).name
                unique.append(r)
            rows = unique
            for d in decisions:
                dec.write("\t".join(d) + "\n")
            for r in rows:
                if r["sample_path"] in seen:
                    raise SystemExit(f"sample name collision: {r['sample_path']}")
                seen.add(r["sample_path"])
                idx.write(json.dumps(r, sort_keys=True) + "\n")
                n_rows += 1
                n_values += r["value_count"]
                n_bytes += r["sample_size_bytes"]
            kept = len(rows)
            print(f"bag={src['cruise_id']}/{src['fileset_id']} vessel={src['vessel']} "
                  f"hex={len(decisions)} kept={kept}")
    print(f"samples={n_rows} values={n_values} bytes={n_bytes}")


if __name__ == "__main__":
    main()
