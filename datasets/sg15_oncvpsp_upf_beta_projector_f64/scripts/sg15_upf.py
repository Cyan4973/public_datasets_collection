#!/usr/bin/env python3
"""Build and verify the SG15 ONCVPSP UPF beta-projector float64 family.

Pure standard library. Reads the pinned tarball in place (no extraction).

build:  select the latest version per (element, SR/FR), parse every
        PP_NONLOCAL/PP_BETA.n block with a regex-based XML-ish parser, emit one
        little-endian float64 sample per pseudopotential, and write the index.
verify: re-derive every sample with an independent line-oriented state-machine
        parser, compare byte-for-byte, re-check index fields, the manifest
        totals, and reject constant or degenerate samples.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import struct
import sys
import tarfile
import tomllib
from pathlib import Path

DATASET_ID = "sg15_oncvpsp_upf_beta_projector_f64"
SERIES_ID = "sg15_oncvpsp_upf_beta_projector_f64"
MEMBER_RE = re.compile(r"^([A-Z][a-z]?)_ONCV_PBE(_FR)?-(1\.[0-9])\.upf$")
EXPECTED_MEMBERS = 219
EXPECTED_SELECTED = 133
EXPECTED_SR = 69
EXPECTED_FR = 64
# Zero tail must begin no later than this many mesh points past the declared
# cutoff_radius_index (observed maximum overshoot over the library is +6).
MAX_TAIL_OVERSHOOT = 16
MAX_SAMPLE_ZERO_FRACTION = 0.90
LICENSE_PHRASE = (
    "this work is licensed under the creative commons attribution-sharealike "
    "4.0 international license"
)
ATTR_RE = re.compile(r'([A-Za-z_]+)\s*=\s*"([^"]*)"')
BETA_RE = re.compile(r"<PP_BETA\.(\d+)\s([^>]*)>(.*?)</PP_BETA\.\1>", re.S)


def fail(message: str) -> None:
    raise SystemExit(f"FATAL: {message}")


def index_attr_ok(raw: str, position: int) -> bool:
    """The UPF writer uses a one-digit Fortran field for index: projectors
    10 and above are written as index="*" (field overflow). Accept "*" only
    there; the PP_BETA.n tag number carries the true position."""
    raw = raw.strip()
    if raw == "*":
        return position >= 10
    return int(raw) == position


def select_members(tar: tarfile.TarFile) -> list[tuple[str, bool, str, tarfile.TarInfo]]:
    """Latest version per (element, fully-relativistic flag)."""
    members = [m for m in tar.getmembers() if m.isfile()]
    if len(members) != EXPECTED_MEMBERS:
        fail(f"expected {EXPECTED_MEMBERS} tar members, found {len(members)}")
    latest: dict[tuple[str, bool], tuple[tuple[int, int], tarfile.TarInfo]] = {}
    for member in members:
        match = MEMBER_RE.match(member.name)
        if not match:
            fail(f"unexpected tar member name {member.name!r}")
        element, fr, version = match.group(1), bool(match.group(2)), match.group(3)
        key = (element, fr)
        vkey = tuple(int(p) for p in version.split("."))
        if key not in latest or vkey > latest[key][0]:
            latest[key] = (vkey, member)
    selected = []
    for (element, fr), (vkey, member) in sorted(latest.items(), key=lambda kv: (kv[0][1], kv[0][0])):
        selected.append((element, fr, f"{vkey[0]}.{vkey[1]}", member))
    n_sr = sum(1 for s in selected if not s[1])
    n_fr = sum(1 for s in selected if s[1])
    if (len(selected), n_sr, n_fr) != (EXPECTED_SELECTED, EXPECTED_SR, EXPECTED_FR):
        fail(f"selection count mismatch total={len(selected)} sr={n_sr} fr={n_fr}")
    return selected


def read_member(tar: tarfile.TarFile, member: tarfile.TarInfo) -> str:
    handle = tar.extractfile(member)
    if handle is None:
        fail(f"cannot read {member.name}")
    return handle.read().decode("ascii")


def parse_upf_regex(text: str, name: str) -> dict:
    """Build-side parser: regex over the whole document."""
    header_match = re.search(r"<PP_HEADER\b(.*?)/>", text, re.S)
    if not header_match:
        fail(f"{name}: no PP_HEADER")
    header = dict(ATTR_RE.findall(header_match.group(1)))
    info_match = re.search(r"<PP_INFO>(.*?)</PP_INFO>", text, re.S)
    if not info_match or LICENSE_PHRASE not in " ".join(info_match.group(1).split()).lower():
        fail(f"{name}: PP_INFO lacks the CC BY-SA 4.0 statement")
    mesh = int(header["mesh_size"].strip())
    nproj = int(header["number_of_proj"].strip())
    nonlocal_match = re.search(r"<PP_NONLOCAL>(.*?)</PP_NONLOCAL>", text, re.S)
    if not nonlocal_match:
        fail(f"{name}: no PP_NONLOCAL")
    blocks = BETA_RE.findall(nonlocal_match.group(1))
    if len(blocks) != nproj:
        fail(f"{name}: {len(blocks)} PP_BETA blocks != number_of_proj {nproj}")
    projectors = []
    for position, (number, attr_text, body) in enumerate(blocks, 1):
        attrs = dict(ATTR_RE.findall(attr_text))
        if int(number) != position or not index_attr_ok(attrs["index"], position):
            fail(f"{name}: PP_BETA order broken at {position}")
        size = int(attrs["size"].strip())
        tokens = body.split()
        if size != mesh or len(tokens) != size:
            fail(f"{name}: PP_BETA.{number} size={size} tokens={len(tokens)} mesh={mesh}")
        values = [float(tok) for tok in tokens]
        projectors.append(
            {
                "values": values,
                "angular_momentum": int(attrs["angular_momentum"].strip()),
                "cutoff_radius_index": int(attrs["cutoff_radius_index"].strip()),
                "cutoff_radius": float(attrs["cutoff_radius"].strip()),
            }
        )
    return {
        "element": header["element"].strip(),
        "relativistic": header["relativistic"].strip(),
        "pseudo_type": header["pseudo_type"].strip(),
        "functional": header["functional"].strip(),
        "mesh_size": mesh,
        "number_of_proj": nproj,
        "projectors": projectors,
    }


def parse_upf_lines(text: str, name: str) -> dict:
    """Verify-side parser: independent line-oriented state machine."""
    lines = text.splitlines()
    header: dict[str, str] = {}
    in_header = False
    in_nonlocal = False
    in_info = False
    info_words: list[str] = []
    projectors: list[dict] = []
    current: dict | None = None
    pending_attrs: list[str] | None = None
    tag_number = 0
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("<PP_INFO>"):
            in_info = True
            continue
        if stripped.startswith("</PP_INFO>"):
            in_info = False
            continue
        if in_info:
            info_words.extend(stripped.split())
            continue
        if stripped.startswith("<PP_HEADER"):
            in_header = True
        if in_header:
            for key, value in ATTR_RE.findall(stripped):
                header[key] = value
            if stripped.endswith("/>"):
                in_header = False
            continue
        if stripped == "<PP_NONLOCAL>":
            in_nonlocal = True
            continue
        if stripped == "</PP_NONLOCAL>":
            in_nonlocal = False
            continue
        if not in_nonlocal:
            continue
        if pending_attrs is not None:
            pending_attrs.append(stripped)
            if stripped.endswith(">"):
                attrs = {}
                for chunk in pending_attrs:
                    for key, value in ATTR_RE.findall(chunk):
                        attrs[key] = value
                current = {"attrs": attrs, "tokens": [], "number": tag_number}
                pending_attrs = None
            continue
        if stripped.startswith("<PP_BETA."):
            tag_number = int(stripped[len("<PP_BETA."):].split()[0].rstrip(">"))
            pending_attrs = [stripped]
            if stripped.endswith(">"):
                attrs = dict(ATTR_RE.findall(stripped))
                current = {"attrs": attrs, "tokens": [], "number": tag_number}
                pending_attrs = None
            continue
        if stripped.startswith("</PP_BETA."):
            if current is None:
                fail(f"{name}: stray {stripped}")
            projectors.append(current)
            current = None
            continue
        if current is not None:
            current["tokens"].extend(stripped.split())
    if LICENSE_PHRASE not in " ".join(info_words).lower():
        fail(f"{name}: license statement missing (verify parser)")
    mesh = int(header["mesh_size"].strip())
    out = []
    for position, proj in enumerate(projectors, 1):
        attrs = proj["attrs"]
        if proj["number"] != position or not index_attr_ok(attrs["index"], position):
            fail(f"{name}: verify index order broken at {position}")
        if int(attrs["size"].strip()) != len(proj["tokens"]) or len(proj["tokens"]) != mesh:
            fail(f"{name}: verify token count mismatch at projector {position}")
        out.append(
            {
                "values": [float(tok) for tok in proj["tokens"]],
                "angular_momentum": int(attrs["angular_momentum"].strip()),
                "cutoff_radius_index": int(attrs["cutoff_radius_index"].strip()),
            }
        )
    if len(out) != int(header["number_of_proj"].strip()):
        fail(f"{name}: verify projector count mismatch")
    return {
        "element": header["element"].strip(),
        "relativistic": header["relativistic"].strip(),
        "mesh_size": mesh,
        "number_of_proj": len(out),
        "projectors": out,
    }


def check_projectors(parsed: dict, name: str) -> dict:
    """Semantic checks shared by both sides; returns per-sample stats."""
    tail_onsets = []
    for position, proj in enumerate(parsed["projectors"], 1):
        values = proj["values"]
        if not all(math.isfinite(v) for v in values):
            fail(f"{name}: non-finite value in PP_BETA.{position}")
        if values[0] != 0.0:
            fail(f"{name}: PP_BETA.{position} r*beta(r=0) is not 0.0")
        nonzero = [i for i, v in enumerate(values) if v != 0.0]
        if len(nonzero) < 10:
            fail(f"{name}: PP_BETA.{position} has only {len(nonzero)} nonzero values")
        onset = nonzero[-1] + 1
        if onset >= len(values):
            fail(f"{name}: PP_BETA.{position} has no exact-zero tail")
        if onset > proj["cutoff_radius_index"] + MAX_TAIL_OVERSHOOT:
            fail(f"{name}: PP_BETA.{position} zero tail starts at {onset}, cutoff index {proj['cutoff_radius_index']}")
        tail_onsets.append(onset)
    flat = [v for proj in parsed["projectors"] for v in proj["values"]]
    zeros = sum(1 for v in flat if v == 0.0)
    zero_fraction = zeros / len(flat)
    if zero_fraction > MAX_SAMPLE_ZERO_FRACTION:
        fail(f"{name}: zero fraction {zero_fraction:.3f} too high")
    if len(set(flat)) < 100:
        fail(f"{name}: degenerate sample ({len(set(flat))} distinct values)")
    return {"flat": flat, "zero_fraction": zero_fraction, "tail_onsets": tail_onsets}


def sample_rel_path(member_name: str) -> str:
    stem = member_name[: -len(".upf")]
    return f"samples/{DATASET_ID}/{SERIES_ID}/{stem}.f64.bin"


def pack(values: list[float]) -> bytes:
    return struct.pack(f"<{len(values)}d", *values)


def cmd_build(args: argparse.Namespace) -> None:
    data_root = Path(args.data_root)
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    out_dir.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*.bin"):
        stale.unlink()
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    rows = []
    aggregate = hashlib.sha256()
    with tarfile.open(args.archive, "r:gz") as tar:
        selected = select_members(tar)
        for element, fr, version, member in selected:
            text = read_member(tar, member)
            parsed = parse_upf_regex(text, member.name)
            expected_rel = "full" if fr else "scalar"
            if parsed["element"] != element or parsed["relativistic"] != expected_rel:
                fail(f"{member.name}: header element/relativistic mismatch {parsed['element']}/{parsed['relativistic']}")
            if parsed["pseudo_type"] != "NC" or parsed["functional"] != "PBE":
                fail(f"{member.name}: unexpected pseudo_type/functional")
            checked = check_projectors(parsed, member.name)
            raw = pack(checked["flat"])
            rel = sample_rel_path(member.name)
            (data_root / rel).write_bytes(raw)
            aggregate.update(raw)
            stored = struct.unpack(f"<{len(checked['flat'])}d", raw)
            rows.append(
                {
                    "dataset_id": DATASET_ID,
                    "series_id": SERIES_ID,
                    "sample_path": rel,
                    "numeric_kind": "float",
                    "bit_width": 64,
                    "float_format": "ieee754",
                    "endianness": "little",
                    "element_size_bytes": 8,
                    "sample_size_bytes": len(raw),
                    "value_count": len(checked["flat"]),
                    "source_member": member.name,
                    "element": element,
                    "relativistic": expected_rel,
                    "sr_fr": "FR" if fr else "SR",
                    "version": version,
                    "number_of_proj": parsed["number_of_proj"],
                    "mesh_size": parsed["mesh_size"],
                    "angular_momenta": [p["angular_momentum"] for p in parsed["projectors"]],
                    "cutoff_radius_index": [p["cutoff_radius_index"] for p in parsed["projectors"]],
                    "zero_tail_onset_index": checked["tail_onsets"],
                    "zero_fraction": round(checked["zero_fraction"], 6),
                    "min": min(stored),
                    "max": max(stored),
                    "sha256": hashlib.sha256(raw).hexdigest(),
                }
            )
            print(f"sample {member.name} proj={parsed['number_of_proj']} mesh={parsed['mesh_size']} values={len(checked['flat'])} zero_frac={checked['zero_fraction']:.3f}")
    with index_path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    counts = sorted(r["value_count"] for r in rows)
    n = len(counts)
    median = counts[n // 2] if n % 2 else (counts[n // 2 - 1] + counts[n // 2]) / 2
    summary = {
        "samples": n,
        "sr_samples": sum(1 for r in rows if r["sr_fr"] == "SR"),
        "fr_samples": sum(1 for r in rows if r["sr_fr"] == "FR"),
        "values": sum(counts),
        "bytes": sum(r["sample_size_bytes"] for r in rows),
        "median_values": median,
        "min_values": counts[0],
        "max_values": counts[-1],
        "zero_fraction_overall": round(
            sum(r["zero_fraction"] * r["value_count"] for r in rows) / sum(counts), 6
        ),
        "samples_over_80pct_zero": [r["source_member"] for r in rows if r["zero_fraction"] > 0.8],
        "aggregate_sha256": aggregate.hexdigest(),
        "selected_members": [r["source_member"] for r in rows],
    }
    stats_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "selected_members"}, indent=2))


def cmd_verify(args: argparse.Namespace) -> None:
    data_root = Path(args.data_root)
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest must declare exactly one primary series")
    series = series[0]
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    by_path = {r["sample_path"]: r for r in rows}
    if len(by_path) != len(rows):
        fail("duplicate sample paths in index")
    on_disk = sorted(p.name for p in (data_root / "samples" / DATASET_ID / SERIES_ID).glob("*.bin"))
    if on_disk != sorted(Path(r["sample_path"]).name for r in rows):
        fail("sample files on disk do not match index")
    aggregate = hashlib.sha256()
    seen = 0
    total_bytes = 0
    with tarfile.open(args.archive, "r:gz") as tar:
        selected = select_members(tar)
        for element, fr, version, member in selected:
            rel = sample_rel_path(member.name)
            row = by_path.get(rel)
            if row is None:
                fail(f"index lacks {rel}")
            parsed = parse_upf_lines(read_member(tar, member), member.name)
            expected_rel = "full" if fr else "scalar"
            if parsed["element"] != element or parsed["relativistic"] != expected_rel:
                fail(f"{member.name}: verify header mismatch")
            checked = check_projectors(parsed, member.name)
            expected = pack(checked["flat"])
            actual = (data_root / rel).read_bytes()
            if actual != expected:
                fail(f"{rel}: bytes differ from independent re-derivation")
            values = struct.unpack(f"<{len(actual) // 8}d", actual)
            if min(values) == max(values):
                fail(f"{rel}: constant sample")
            checks = {
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "numeric_kind": "float",
                "bit_width": 64,
                "float_format": "ieee754",
                "endianness": "little",
                "element_size_bytes": 8,
                "sample_size_bytes": len(actual),
                "value_count": len(values),
                "source_member": member.name,
                "element": element,
                "sr_fr": "FR" if fr else "SR",
                "version": version,
                "number_of_proj": parsed["number_of_proj"],
                "mesh_size": parsed["mesh_size"],
                "min": min(values),
                "max": max(values),
                "sha256": hashlib.sha256(actual).hexdigest(),
            }
            for key, value in checks.items():
                if row.get(key) != value:
                    fail(f"{rel}: index field {key}={row.get(key)!r} expected {value!r}")
            if abs(row["zero_fraction"] - checked["zero_fraction"]) > 1e-6:
                fail(f"{rel}: zero_fraction mismatch")
            aggregate.update(actual)
            total_bytes += len(actual)
            seen += 1
    if seen != len(rows):
        fail(f"index has {len(rows)} rows, re-derived {seen}")
    if series["sample_count"] != seen or series["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {series['sample_count']}/{series['total_size_bytes']} != realized {seen}/{total_bytes}")
    counts = sorted(r["value_count"] for r in rows)
    median = counts[len(counts) // 2] if len(counts) % 2 else (counts[len(counts) // 2 - 1] + counts[len(counts) // 2]) / 2
    if median < 1000 or sum(counts) < 10000:
        fail(f"floor not met: values={sum(counts)} median={median}")
    stats = json.loads((data_root / "filtered" / DATASET_ID / "ingest_stats.json").read_text(encoding="utf-8"))
    if stats["aggregate_sha256"] != aggregate.hexdigest():
        fail("aggregate sha256 mismatch against build stats")
    print(f"verify_ok samples={seen} values={sum(counts)} bytes={total_bytes} median={median} aggregate_sha256={aggregate.hexdigest()}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--archive", required=True)
        p.add_argument("--data-root", required=True)
        if name == "verify":
            p.add_argument("--manifest", required=True)
    args = parser.parse_args()
    if args.command == "build":
        cmd_build(args)
    else:
        cmd_verify(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
