#!/usr/bin/env python3
"""Build: stream the run-folder tar.gz with stdlib tarfile and emit, for each
sequencing cycle, the per-cluster base-call bytes of
Data/Intensities/BaseCalls/L001/C<n>.1/s_1_1101.bcl (bytes[4:], unchanged) as
one raw uint8 sample. Usage: bcl_build.py TAR RUNINFO SAMPLES_DIR INDEX_DIR FILTER_DIR DATA_ROOT
"""
from __future__ import annotations

import collections
import gzip
import hashlib
import json
import re
import shutil
import struct
import sys
import tarfile
import xml.etree.ElementTree as ET
from pathlib import Path

DATASET_ID = "nfcore_demultiplex_miseq_bcl_basecall_bytes_u8"
SERIES_ID = "bcl_basecall_byte_u8"
RUN_ID = "220422_M11111_0222_000000000-K9H97"
MEMBER_RE = re.compile(
    r"^(?:\./)?" + re.escape(RUN_ID)
    + r"/Data/Intensities/BaseCalls/L001/C(\d+)\.1/s_1_1101\.bcl(\.gz)?$"
)
RUNINFO_RE = re.compile(r"^(?:\./)?" + re.escape(RUN_ID) + r"/RunInfo\.xml$")
MAX_PRIMARY_BYTES = 1_000_000_000


def parse_runinfo(raw: bytes) -> dict:
    root = ET.fromstring(raw)
    run = root.find("Run")
    reads = run.findall("Reads/Read")
    layout = run.find("FlowcellLayout")
    return {
        "run_id": run.get("Id"),
        "instrument": run.findtext("Instrument"),
        "flowcell": run.findtext("Flowcell"),
        "reads": [(int(r.get("Number")), int(r.get("NumCycles")), r.get("IsIndexedRead")) for r in reads],
        "layout": dict(layout.attrib) if layout is not None else {},
    }


def bcl_payload(raw: bytes, name: str) -> bytes:
    """Strip the uint32 LE cluster-count header after checking it."""
    if len(raw) < 4:
        raise ValueError(f"{name}: shorter than the 4-byte header")
    (n,) = struct.unpack_from("<I", raw, 0)
    if n != len(raw) - 4:
        raise ValueError(f"{name}: header cluster count {n} != remaining length {len(raw) - 4}")
    return raw[4:]


def classify_ignored(name: str) -> str:
    base = name.rsplit("/", 1)[-1]
    if base.startswith("._"):
        return "appledouble"
    for ext in (".filter", ".locs", ".stats", ".control", ".bin", ".xml", ".bcl", ".bcl.gz"):
        if base.endswith(ext):
            return ext.lstrip(".")
    return "other"


def build(tar_path: Path, runinfo_path: Path, samples_dir: Path, index_dir: Path, filter_dir: Path, data_root: Path) -> None:
    runinfo_raw = runinfo_path.read_bytes()
    ri = parse_runinfo(runinfo_raw)
    if ri["run_id"] != RUN_ID or len(ri["reads"]) != 1:
        raise SystemExit(f"unexpected RunInfo: {ri}")
    ncycles = ri["reads"][0][1]

    out_dir = samples_dir / SERIES_ID
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    index_dir.mkdir(parents=True, exist_ok=True)
    filter_dir.mkdir(parents=True, exist_ok=True)

    found: dict[int, dict] = {}
    ignored = collections.Counter()
    tar_runinfo = None
    with tarfile.open(tar_path, mode="r|gz") as tf:
        for m in tf:
            if not m.isfile():
                continue
            if RUNINFO_RE.match(m.name):
                tar_runinfo = tf.extractfile(m).read()
                continue
            mm = MEMBER_RE.match(m.name)
            if not mm:
                ignored[classify_ignored(m.name)] += 1
                continue
            cycle = int(mm.group(1))
            if cycle in found:
                raise SystemExit(f"duplicate BCL member for cycle {cycle}: {m.name}")
            raw = tf.extractfile(m).read()
            if mm.group(2):
                raw = gzip.decompress(raw)
            payload = bcl_payload(raw, m.name)
            out = out_dir / f"C{cycle:03d}_s_1_1101.bin"
            out.write_bytes(payload)
            hist = collections.Counter(payload)
            if len(hist) < 2:
                raise SystemExit(f"cycle {cycle}: constant payload")
            found[cycle] = {
                "member": m.name,
                "member_gzip": bool(mm.group(2)),
                "path": out,
                "clusters": len(payload),
                "no_call": hist.get(0, 0),
                "min": min(hist),
                "max": max(hist),
                "distinct": len(hist),
                "sha256": hashlib.sha256(payload).hexdigest(),
            }

    if tar_runinfo is not None and tar_runinfo != runinfo_raw:
        # Not fatal by itself only if the parsed cycle structure agrees.
        if parse_runinfo(tar_runinfo)["reads"] != ri["reads"]:
            raise SystemExit("RunInfo.xml inside the tarball disagrees with the pinned RunInfo.xml")
    missing = sorted(set(range(1, ncycles + 1)) - set(found))
    extra = sorted(set(found) - set(range(1, ncycles + 1)))
    if missing or extra:
        raise SystemExit(f"cycle set mismatch: missing={missing} extra={extra}")
    clusters = {v["clusters"] for v in found.values()}
    if len(clusters) != 1:
        raise SystemExit(f"cluster counts differ across cycles: {sorted(clusters)}")

    rows = []
    total = 0
    total_no_call = 0
    for cycle in range(1, ncycles + 1):
        f = found[cycle]
        total += f["clusters"]
        total_no_call += f["no_call"]
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "role": "primary",
            "sample_path": f["path"].relative_to(data_root).as_posix(),
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": f["clusters"],
            "value_count": f["clusters"],
            "sample_geometry": "per_cluster_sequence_1d",
            "sample_rank": 1,
            "sample_axes": ["cluster"],
            "natural_record_kind": "illumina_rta_per_cycle_bcl_file",
            "run_id": RUN_ID,
            "lane": 1,
            "tile": 1101,
            "cycle": cycle,
            "source_member": f["member"],
            "source_member_gzip": f["member_gzip"],
            "cluster_count": f["clusters"],
            "no_call_count": f["no_call"],
            "min": f["min"],
            "max": f["max"],
            "distinct_values": f["distinct"],
            "sha256": f["sha256"],
        })
    if total > MAX_PRIMARY_BYTES:
        raise SystemExit(f"primary output {total} exceeds cap")
    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    stats = {
        "dataset_id": DATASET_ID,
        "runinfo": ri,
        "tar_runinfo_present": tar_runinfo is not None,
        "tar_runinfo_identical": tar_runinfo == runinfo_raw if tar_runinfo is not None else None,
        "cycles": ncycles,
        "clusters_per_cycle": clusters.pop(),
        "sample_count": len(rows),
        "total_bytes": total,
        "no_call_count": total_no_call,
        "no_call_fraction": total_no_call / total,
        "ignored_members": dict(sorted(ignored.items())),
    }
    (filter_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({k: stats[k] for k in ("sample_count", "total_bytes", "clusters_per_cycle", "no_call_fraction", "ignored_members")}, sort_keys=True))


if __name__ == "__main__":
    a = sys.argv[1:]
    if len(a) != 6:
        raise SystemExit(__doc__)
    build(*(Path(x) for x in a))
