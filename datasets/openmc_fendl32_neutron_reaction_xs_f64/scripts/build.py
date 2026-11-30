#!/usr/bin/env python3
"""Build FENDL-3.2 (OpenMC HDF5) MT2 / MT102 294 K cross-section samples.

Streams the pinned ``fendl32.tar.xz`` sequentially (tarfile mode ``r|xz``),
reads only ``fendl-3.2-hdf5/neutron/*.h5`` members, and for each nuclide
emits the stored little-endian float64 ``xs`` vectors of
``reactions/reaction_002/294K`` (elastic) and ``reactions/reaction_102/294K``
(radiative capture) unchanged, plus the nuclide's ``energy/294K`` grid as an
auxiliary series.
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
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from openmc_h5 import H5Error, Reader  # noqa: E402

DATASET_ID = "openmc_fendl32_neutron_reaction_xs_f64"
PREFIX = "fendl-3.2-hdf5/"
NEUTRON_RE = re.compile(r"^fendl-3\.2-hdf5/neutron/([A-Za-z]{1,2}\d{1,3}(?:_m\d)?)\.h5$")
TEMPERATURE = "294K"
MIN_VALUES = 1000
EXPECTED_NEUTRON_NUCLIDES = 192
SERIES = {
    "elastic_mt002_294k_xs_barn_f64": ("reaction_002", 2),
    "capture_mt102_294k_xs_barn_f64": ("reaction_102", 102),
}
AUX_SERIES = "energy_grid_294k_ev_f64"


def check_finite(values, label: str) -> None:
    for v in values:
        if not math.isfinite(v):
            raise SystemExit(f"FATAL: non-finite value in {label}")


def extract_nuclide(buf: bytes, nuclide: str) -> dict:
    """Return the decoded records of one OpenMC neutron HDF5 file."""
    r = Reader(buf)
    root = r.group_links(r.root_oh)
    if list(root) != [nuclide]:
        raise SystemExit(f"FATAL: {nuclide}.h5 root links {sorted(root)} != [{nuclide!r}]")
    file_attrs = r.object_attrs("/")
    if file_attrs.get("filetype") != "data_neutron":
        raise SystemExit(f"FATAL: {nuclide}.h5 filetype attribute {file_attrs.get('filetype')!r} != 'data_neutron'")
    nattrs = r.object_attrs(f"/{nuclide}")
    for key in ("Z", "A", "metastable"):
        if not isinstance(nattrs.get(key), int):
            raise SystemExit(f"FATAL: {nuclide} lacks integer attribute {key}")
    kts = sorted(r.group_links(r.resolve(f"/{nuclide}/kTs")))
    egroups = sorted(r.group_links(r.resolve(f"/{nuclide}/energy")))
    if TEMPERATURE not in kts or TEMPERATURE not in egroups:
        raise SystemExit(f"FATAL: {nuclide} lacks {TEMPERATURE} (kTs={kts}, energy={egroups})")
    energy = r.read_dataset(f"/{nuclide}/energy/{TEMPERATURE}")
    if len(energy.shape) != 1 or energy.dtype.kind != "float" or energy.dtype.size != 8:
        raise SystemExit(f"FATAL: {nuclide} energy grid is not a 1-D float64 dataset")
    nes = energy.shape[0]
    evals = struct.unpack(f"<{nes}d", energy.raw)
    check_finite(evals, f"{nuclide} energy")
    if evals[0] <= 0 or any(b < a for a, b in zip(evals, evals[1:])):
        raise SystemExit(f"FATAL: {nuclide} energy grid is not positive and non-decreasing")
    out = {"nuclide": nuclide, "Z": nattrs["Z"], "A": nattrs["A"], "metastable": nattrs["metastable"],
           "temperatures": kts, "energy_raw": energy.raw, "energy_count": nes,
           "energy_min": evals[0], "energy_max": evals[-1], "series": {}, "missing": []}
    for sid, (group, mt) in SERIES.items():
        gpath = f"/{nuclide}/reactions/{group}"
        if not r.has(gpath):
            out["missing"].append(sid)
            continue
        gattrs = r.object_attrs(gpath)
        if gattrs.get("mt") != mt:
            raise SystemExit(f"FATAL: {gpath} mt attribute {gattrs.get('mt')} != {mt}")
        ds = r.read_dataset(f"{gpath}/{TEMPERATURE}/xs")
        if len(ds.shape) != 1 or ds.dtype.kind != "float" or ds.dtype.size != 8:
            raise SystemExit(f"FATAL: {gpath} xs is not a 1-D float64 dataset")
        thr = ds.attrs.get("threshold_idx")
        if not isinstance(thr, int) or thr < 0 or thr >= nes:
            raise SystemExit(f"FATAL: {gpath} threshold_idx {thr!r} invalid for grid of {nes}")
        n = ds.shape[0]
        if n != nes - thr:
            raise SystemExit(f"FATAL: {gpath} xs length {n} != energy grid {nes} - threshold_idx {thr}")
        vals = struct.unpack(f"<{n}d", ds.raw)
        check_finite(vals, gpath)
        out["series"][sid] = {"raw": ds.raw, "values": vals, "threshold_idx": thr,
                              "redundant": gattrs.get("redundant"),
                              "continuations": ds.continuation_count}
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--archive", required=True, type=Path)
    ap.add_argument("--data-root", required=True, type=Path)
    ap.add_argument("--expected-nuclides", type=int, default=EXPECTED_NEUTRON_NUCLIDES,
                    help="only for the synthetic end-to-end self-test")
    args = ap.parse_args()
    expected_nuclides = args.expected_nuclides

    data_root = args.data_root
    samples_root = data_root / "samples" / DATASET_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"
    for sid in list(SERIES) + [AUX_SERIES]:
        d = samples_root / sid
        d.mkdir(parents=True, exist_ok=True)
        for old in d.glob("*.bin"):
            old.unlink()
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)

    xml_nuclides: list[str] = []
    members = Counter()
    records: list[dict] = []
    with tarfile.open(args.archive, mode="r|xz") as tf:
        for member in tf:
            name = member.name
            if not name.startswith(PREFIX.rstrip("/")):
                raise SystemExit(f"FATAL: unexpected archive member {name!r}")
            if not member.isfile():
                members["dir_or_other"] += 1
                continue
            if name == PREFIX + "cross_sections.xml":
                text = tf.extractfile(member).read().decode("utf-8")
                xml_nuclides = re.findall(r'materials="([^"]+)" path="neutron/[^"]+" type="neutron"', text)
                members["cross_sections_xml"] += 1
                continue
            if name.startswith(PREFIX + "photon/"):
                members["photon_skipped"] += 1
                continue
            m = NEUTRON_RE.match(name)
            if not m:
                members["other_skipped"] += 1
                print(f"skip_member {name}")
                continue
            members["neutron_h5"] += 1
            nuclide = m.group(1)
            buf = tf.extractfile(member).read()
            if len(buf) != member.size:
                raise SystemExit(f"FATAL: short read of {name}")
            try:
                rec = extract_nuclide(buf, nuclide)
            except H5Error as exc:
                raise SystemExit(f"FATAL: {name}: {exc}")
            rec["member"] = name
            rec["member_sha256"] = hashlib.sha256(buf).hexdigest()
            records.append(rec)
            print(f"nuclide {nuclide} Z={rec['Z']} A={rec['A']} grid={rec['energy_count']} "
                  f"series={sorted(rec['series'])} missing={rec['missing']}", flush=True)

    if members["cross_sections_xml"] != 1:
        raise SystemExit("FATAL: cross_sections.xml not found exactly once")
    if len(records) != expected_nuclides or len(xml_nuclides) != expected_nuclides:
        raise SystemExit(f"FATAL: expected {expected_nuclides} neutron nuclides, archive has "
                         f"{len(records)} files and cross_sections.xml lists {len(xml_nuclides)}")
    if sorted(r["nuclide"] for r in records) != sorted(xml_nuclides):
        raise SystemExit("FATAL: neutron member names disagree with cross_sections.xml")

    records.sort(key=lambda r: (r["Z"], r["A"], r["metastable"], r["nuclide"]))
    rows: list[dict] = []
    stats: dict = {"dataset_id": DATASET_ID, "archive_members": dict(members),
                   "neutron_nuclides": len(records), "min_values": MIN_VALUES, "series": {}}
    aux_needed: set[str] = set()
    for sid in SERIES:
        seen_hashes: dict[str, str] = {}
        st = {"kept": 0, "missing_reaction": [], "short": [], "duplicate_of": {}, "values": 0, "bytes": 0,
              "negative_values": 0, "zero_values": 0, "threshold_idx_nonzero": [],
              "max_mode_fraction": 0.0, "max_mode_nuclide": None, "mode_fraction_over_0_5": []}
        for rec in records:
            nuc = rec["nuclide"]
            if sid in rec["missing"]:
                st["missing_reaction"].append(nuc)
                continue
            s = rec["series"][sid]
            vals = s["values"]
            n = len(vals)
            if n < MIN_VALUES:
                st["short"].append([nuc, n])
                continue
            digest = hashlib.sha256(s["raw"]).hexdigest()
            if digest in seen_hashes:
                st["duplicate_of"][nuc] = seen_hashes[digest]
                continue
            seen_hashes[digest] = nuc
            vmin, vmax = min(vals), max(vals)
            if vmin == vmax:
                raise SystemExit(f"FATAL: {sid} {nuc} is constant")
            mode_value, mode_count = Counter(vals).most_common(1)[0]
            frac = mode_count / n
            if frac > st["max_mode_fraction"]:
                st["max_mode_fraction"], st["max_mode_nuclide"] = frac, nuc
            if frac > 0.5:
                st["mode_fraction_over_0_5"].append([nuc, round(frac, 4), mode_value])
            neg = sum(1 for v in vals if v < 0)
            st["negative_values"] += neg
            st["zero_values"] += sum(1 for v in vals if v == 0)
            if s["threshold_idx"]:
                st["threshold_idx_nonzero"].append([nuc, s["threshold_idx"]])
            fname = f"{rec['Z']:03d}_{nuc}.bin"
            path = samples_root / sid / fname
            path.write_bytes(s["raw"])
            rows.append({
                "dataset_id": DATASET_ID, "series_id": sid,
                "sample_path": str(path.relative_to(data_root)),
                "numeric_kind": "float", "bit_width": 64, "float_format": "ieee754",
                "endianness": "little", "element_size_bytes": 8,
                "sample_size_bytes": len(s["raw"]), "value_count": n,
                "role": "primary", "nuclide": nuc, "Z": rec["Z"], "A": rec["A"],
                "metastable": rec["metastable"], "mt": SERIES[sid][1], "temperature": TEMPERATURE,
                "threshold_idx": s["threshold_idx"], "energy_grid_points": rec["energy_count"],
                "min": vmin, "max": vmax, "negative_values": neg,
                "mode_fraction": round(frac, 6), "sha256": digest, "source_member": rec["member"],
            })
            aux_needed.add(nuc)
            st["kept"] += 1
            st["values"] += n
            st["bytes"] += len(s["raw"])
        stats["series"][sid] = st
        print(f"series {sid}: kept={st['kept']} missing={len(st['missing_reaction'])} "
              f"short={len(st['short'])} duplicates={len(st['duplicate_of'])} values={st['values']} "
              f"bytes={st['bytes']} negative={st['negative_values']} zero={st['zero_values']} "
              f"max_mode_fraction={st['max_mode_fraction']:.4f} ({st['max_mode_nuclide']})")

    aux = {"kept": 0, "values": 0, "bytes": 0}
    for rec in records:
        if rec["nuclide"] not in aux_needed:
            continue
        fname = f"{rec['Z']:03d}_{rec['nuclide']}.bin"
        path = samples_root / AUX_SERIES / fname
        path.write_bytes(rec["energy_raw"])
        rows.append({
            "dataset_id": DATASET_ID, "series_id": AUX_SERIES,
            "sample_path": str(path.relative_to(data_root)),
            "numeric_kind": "float", "bit_width": 64, "float_format": "ieee754",
            "endianness": "little", "element_size_bytes": 8,
            "sample_size_bytes": len(rec["energy_raw"]), "value_count": rec["energy_count"],
            "role": "auxiliary", "nuclide": rec["nuclide"], "Z": rec["Z"], "A": rec["A"],
            "metastable": rec["metastable"], "temperature": TEMPERATURE,
            "min": rec["energy_min"], "max": rec["energy_max"],
            "sha256": hashlib.sha256(rec["energy_raw"]).hexdigest(), "source_member": rec["member"],
        })
        aux["kept"] += 1
        aux["values"] += rec["energy_count"]
        aux["bytes"] += len(rec["energy_raw"])
    stats["series"][AUX_SERIES] = aux
    print(f"series {AUX_SERIES} (auxiliary): kept={aux['kept']} values={aux['values']} bytes={aux['bytes']}")

    stats["nuclides"] = [{"nuclide": r["nuclide"], "Z": r["Z"], "A": r["A"], "metastable": r["metastable"],
                          "energy_grid_points": r["energy_count"], "temperatures": r["temperatures"],
                          "missing": r["missing"], "member_sha256": r["member_sha256"]} for r in records]
    with index_path.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    stats_path.write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    primary = [r for r in rows if r["role"] == "primary"]
    counts = sorted(r["value_count"] for r in primary)
    median = counts[len(counts) // 2] if len(counts) % 2 else (counts[len(counts) // 2 - 1] + counts[len(counts) // 2]) / 2
    print(f"primary_samples={len(primary)} primary_values={sum(counts)} "
          f"primary_bytes={sum(r['sample_size_bytes'] for r in primary)} median_values={median}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
