#!/usr/bin/env python3
"""Independent verifier for ncnr_bt1_powder_diffraction_counts_u16.

Re-decodes every pinned .bt1 file with a decoder written separately from
scripts/bt1_parse.py: every body line is classified into one symbol
(S = '$ M4=' step line, A = numeric '$' auxiliary line, M = '$' message line
with letters, C = count line, E = empty, X = anything else) and the symbol
string must match one of two grammars:

    block layout : ^(M*SA?C+)+M*$  with A present for all steps or none
    stream layout: ^C+$

It then re-applies the selection rule (RAW type, NEUT preset, 32 detectors,
CU311 monochromator, >= 1000 values, max <= 65535, not all zero, first
occurrence of each payload), byte-compares every emitted sample, recomputes
min/max from the stored uint16 values, checks the decision log, the index and
the manifest scope, and rejects constant or degenerate output.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "ncnr_bt1_powder_diffraction_counts_u16"
SERIES_ID = "bt1_cu311_detector_counts_u16"
BLOCK_RE = re.compile(r"^(M*SA?C+)+M*$")
STREAM_RE = re.compile(r"^C+$")
INT_RE = re.compile(r"\d+")


class Bad(Exception):
    pass


class NotAngle(Bad):
    pass


def classify(line: str) -> str:
    s = line.strip()
    if not s:
        return "E"
    if line.startswith("$"):
        if "M4=" in line[:6]:
            return "S"
        if re.fullmatch(r"\$[0-9 .+-]*", line):
            return "A"
        if re.search(r"[A-Za-z]", line):
            return "M"
        return "X"
    if re.fullmatch(r"[0-9, ]+", s):
        return "C"
    return "X"


def decode(text: str) -> dict:
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    while lines and not lines[-1].strip():
        lines.pop()
    if len(lines) < 12:
        raise Bad("short file")
    parts = lines[0].strip().split("'")
    # '' name ' ' date ' <ints> mon prf ' tag ' npts ' type ''
    if len(parts) != 9 or parts[0] != "" or parts[8].strip() != "":
        raise Bad("line 1 quoting")
    tag, type_ = parts[5], parts[7]
    try:
        npts = int(parts[6].split()[0])
        int(parts[4].split()[-1])
        float(parts[4].split()[-2])
    except (ValueError, IndexError) as exc:
        raise Bad("line 1 fields") from exc
    toks = lines[3].split()
    try:
        ndet = int(toks[11])
    except (ValueError, IndexError) as exc:
        raise Bad("#Det") from exc
    mono = ""
    start = None
    for i, ln in enumerate(lines[:80]):
        if "Relative Scalefactors" in ln and ln.lstrip().startswith("Detector"):
            mono = ln.split()[-1].upper() if len(ln.split()) > 3 else ""
        if ln.lstrip().startswith("Data in"):
            start = i + 1
            break
    if start is None:
        raise Bad("no data marker")
    body = [ln for ln in lines[start:]]
    sym = "".join(classify(ln) for ln in body)
    compact = sym.replace("E", "")
    kept = [ln for ln, c in zip(body, sym) if c != "E"]
    steps = []
    if "S" in compact:
        if not BLOCK_RE.match(compact):
            raise Bad("block grammar")
        with_aux = compact.count("SA")
        n_s = compact.count("S")
        if with_aux not in (0, n_s):
            raise Bad("inconsistent aux lines")
        cur = None
        for ln, c in zip(kept, compact):
            if c == "S":
                if cur is not None:
                    steps.append(cur)
                cur = []
            elif c == "C":
                cur.extend(int(t) for t in INT_RE.findall(ln))
            elif c == "M" and cur is not None:
                steps.append(cur)
                cur = None
        if cur is not None:
            steps.append(cur)
        if any(len(s) != ndet for s in steps):
            raise Bad("step width")
    else:
        # no '$ M4=' step line: a '$' line opening with KEY=<number> (T=, C=)
        # marks a temperature / fixed-position scan, not a 2-theta step scan
        if any(re.match(r"\$ *[A-Z]\w*= *-?[0-9.]", ln) for ln, c in zip(kept, compact) if c == "M"):
            raise NotAngle("non-angle steps")
        if not STREAM_RE.match(compact):
            raise Bad("stream grammar")
        flat = [int(t) for ln in kept for t in INT_RE.findall(ln)]
        if not flat or len(flat) % ndet:
            raise Bad("stream length")
        steps = [flat[k:k + ndet] for k in range(0, len(flat), ndet)]
    if not steps or len(steps) > npts:
        raise Bad("step count")
    return {"tag": tag, "type": type_, "ndet": ndet, "mono": mono, "steps": steps}


def expected_decision(text: str):
    try:
        rec = decode(text)
    except NotAngle:
        return "exclude_not_angle_scan", None
    except Bad:
        return "reject_parse_error", None
    if rec["type"] != "RAW":
        return "exclude_type_not_raw", None
    if rec["tag"] != "NEUT":
        return "exclude_preset_not_neut", None
    if rec["ndet"] != 32:
        return "exclude_ndet_not_32", None
    if rec["mono"] != "CU311":
        return "exclude_mono_not_cu311", None
    nd, ns = rec["ndet"], len(rec["steps"])
    values = [rec["steps"][s][d] for d in range(nd) for s in range(ns)]
    if len(values) < 1000:
        return "exclude_short_scan", None
    if max(values) > 65535:
        return "reject_count_above_u16", None
    if max(values) == 0:
        return "exclude_all_zero", None
    if len(set(values)) < 16:
        return "exclude_low_information", None
    return "keep", (values, nd, ns)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo-root", required=True)
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--recipe-dir", required=True)
    args = ap.parse_args()
    repo = Path(args.repo_root)
    data = Path(args.data_dir)
    if not data.is_absolute():
        data = repo / data
    recipe = Path(args.recipe_dir)
    errors: list[str] = []

    def err(msg: str) -> None:
        errors.append(msg)
        if len(errors) > 50:
            raise SystemExit("too many errors:\n" + "\n".join(errors))

    with (recipe / "sources.tsv").open(encoding="utf-8") as handle:
        head = handle.readline().rstrip("\n").split("\t")
        sources = [dict(zip(head, ln.rstrip("\n").split("\t"))) for ln in handle if ln.strip()]
    decisions = [json.loads(ln) for ln in (data / "filtered" / DATASET_ID / "decisions.jsonl").read_text(encoding="utf-8").splitlines() if ln.strip()]
    if [d["path"] for d in decisions] != [s["path"] for s in sources]:
        raise SystemExit("decision log does not cover sources.tsv in order")
    index = [json.loads(ln) for ln in (data / "index" / DATASET_ID / "samples.jsonl").read_text(encoding="utf-8").splitlines() if ln.strip()]
    by_src = {r["source_path"]: r for r in index}
    if len(by_src) != len(index):
        err("duplicate source_path in index")
    raw = data / "downloads" / DATASET_ID / "raw"
    seen = set()
    n_keep = 0
    reason_counts: dict[str, int] = {}
    for src, dec in zip(sources, decisions):
        blob_src = (raw / src["path"].replace("/", "__")).read_bytes()
        if hashlib.sha256(blob_src).hexdigest() != src["sha256"]:
            err(f"source sha mismatch {src['path']}")
            continue
        want, payload = expected_decision(blob_src.decode("latin-1"))
        if payload is not None:
            values, nd, ns = payload
            blob = struct.pack(f"<{len(values)}H", *values)
            digest = hashlib.sha256(blob).hexdigest()
            if digest in seen:
                want = "exclude_duplicate_payload"
            else:
                seen.add(digest)
        reason_counts[want] = reason_counts.get(want, 0) + 1
        if dec["decision"] != want:
            err(f"decision mismatch {src['path']}: build={dec['decision']} verify={want}")
            continue
        if want != "keep":
            if src["path"] in by_src:
                err(f"excluded source present in index {src['path']}")
            continue
        n_keep += 1
        row = by_src.get(src["path"])
        if row is None:
            err(f"kept source missing from index {src['path']}")
            continue
        sample = data / row["sample_path"]
        stored = sample.read_bytes()
        if stored != blob:
            err(f"sample bytes differ {row['sample_path']}")
            continue
        vals = struct.unpack(f"<{len(stored) // 2}H", stored)
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint",
            "bit_width": 16, "endianness": "little", "element_size_bytes": 2,
            "sample_size_bytes": len(stored), "value_count": len(vals),
            "min": min(vals), "max": max(vals), "sample_sha256": digest,
            "sample_shape": [nd, ns], "monochromator": "CU311", "source_sha256": src["sha256"],
            "source_url": "https://www.ncnr.nist.gov/pub/ncnrdata/bt1/" + src["path"],
        }
        for key, value in checks.items():
            if row.get(key) != value:
                err(f"index field {key} mismatch for {row['sample_path']}: {row.get(key)!r} != {value!r}")
        if min(vals) == max(vals):
            err(f"constant sample {row['sample_path']}")
        if len(set(vals)) < 16:
            err(f"degenerate sample (<16 distinct values) {row['sample_path']}")
    if n_keep != len(index):
        err(f"index has {len(index)} rows, verifier keeps {n_keep}")
    out_dir = data / "samples" / DATASET_ID / SERIES_ID
    on_disk = {p.name for p in out_dir.iterdir()}
    indexed = {Path(r["sample_path"]).name for r in index}
    if on_disk != indexed:
        err(f"sample directory has {len(on_disk - indexed)} unindexed and {len(indexed - on_disk)} missing files")

    manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    series = {s["id"]: s for s in manifest["series"]}[SERIES_ID]
    total = sum(r["sample_size_bytes"] for r in index)
    if series["sample_count"] != len(index) or series["total_size_bytes"] != total:
        err(f"manifest scope mismatch: manifest {series['sample_count']}/{series['total_size_bytes']} vs realized {len(index)}/{total}")
    counts = sorted(r["value_count"] for r in index)
    median = counts[len(counts) // 2] if len(counts) % 2 else (counts[len(counts) // 2 - 1] + counts[len(counts) // 2]) / 2
    if sum(counts) < 10000 or median < 1000:
        err(f"below floor: values={sum(counts)} median={median}")
    if len({r["max"] for r in index}) < 10:
        err("degenerate: fewer than 10 distinct per-sample maxima")
    if errors:
        raise SystemExit("verify FAILED:\n" + "\n".join(errors))
    print(json.dumps({"verify": "ok", "samples": len(index), "values": sum(counts), "bytes": total,
                      "median_values": median, "decisions": dict(sorted(reason_counts.items()))}))


if __name__ == "__main__":
    main()
