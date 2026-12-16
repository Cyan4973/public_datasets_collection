#!/usr/bin/env python3
"""Shared VolumeServer `cell` response validation for download/build/verify.

CLI:
  volserver_entry.py check ENTRIES_TSV PDB_ID RESPONSE.bcif LEDGER_TSV
      validate one downloaded response against the pinned row, append
      "pdb_id\tfofc2_sha256\tfofc_sha256" to LEDGER_TSV.
"""
from __future__ import annotations

import csv
import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bcif_volume as bv  # noqa: E402

SERVER_VERSION = "0.9.8"
ENCODER = "VolumeServer 0.9.8"
MAPS = (("2FO-FC", "2Fo-Fc", "fofc2"), ("FO-FC", "Fo-Fc", "fofc"))


def load_entries(tsv: str | Path) -> list[dict]:
    with open(tsv, newline="") as fh:
        rows = list(csv.DictReader(fh, delimiter="\t"))
    ids = [r["pdb_id"] for r in rows]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate pdb_id in entries.tsv")
    return rows


def decode_response(path: str | Path) -> dict:
    doc = bv.unpackb(Path(path).read_bytes())
    if doc.get("encoder") != ENCODER:
        raise ValueError(f"encoder {doc.get('encoder')!r} != {ENCODER!r}")
    bl = bv.blocks(doc)
    if set(bl) != {"SERVER", "2FO-FC", "FO-FC"}:
        raise ValueError(f"unexpected data blocks {sorted(bl)}")
    server = bv.category_row(bl["SERVER"]["_density_server_result"])
    out = {"encoder": doc["encoder"], "bcif_version": doc.get("version"), "server": server, "maps": {}}
    for block, name, key in MAPS:
        info = bv.volume_info(bl[block]["_volume_data_3d_info"])
        codes, iq = bv.quantized_volume_codes(bl[block]["_volume_data_3d"])
        out["maps"][key] = {"block": block, "name": name, "info": info, "codes": codes, "iq": iq}
    return out


def _f(x) -> float:
    return float(x)


def check_against_pin(dec: dict, pin: dict) -> dict:
    """Raise ValueError on any deviation; return per-map metadata (no codes)."""
    pid = pin["pdb_id"]
    s = dec["server"]
    if s.get("server_version") != SERVER_VERSION:
        raise ValueError(f"{pid}: server_version {s.get('server_version')!r} != {SERVER_VERSION}")
    for k, want in (("is_empty", "no"), ("has_error", "no"), ("query_source_id", f"x-ray/{pid}"),
                    ("query_type", "box"), ("query_box_type", "cell")):
        if s.get(k) != want:
            raise ValueError(f"{pid}: SERVER.{k}={s.get(k)!r} != {want!r}")
    sc_pin = [int(v) for v in pin["sample_count"].split(",")]
    ao_pin = [int(v) for v in pin["axis_order"].split(",")]
    nvox = sc_pin[0] * sc_pin[1] * sc_pin[2]
    if nvox != int(pin["voxels"]):
        raise ValueError(f"{pid}: pinned voxels inconsistent")
    meta = {}
    for _block, name, key in MAPS:
        m = dec["maps"][key]
        info, iq, codes = m["info"], m["iq"], m["codes"]
        if info["name"] != name:
            raise ValueError(f"{pid}: map name {info['name']!r} != {name!r}")
        if int(info["sample_rate"]) != 1:
            raise ValueError(f"{pid}/{name}: sample_rate {info['sample_rate']} != 1 (downsampled response)")
        sc = [int(info[f"sample_count[{i}]"]) for i in range(3)]
        ao = [int(info[f"axis_order[{i}]"]) for i in range(3)]
        if sc != sc_pin or ao != ao_pin:
            raise ValueError(f"{pid}/{name}: sample_count {sc} / axis_order {ao} differ from pin {sc_pin}/{ao_pin}")
        # Fractional box must be the whole cell. The server's fractional
        # arithmetic can report e.g. dimensions[0] = 0.9999999999999999 for
        # triclinic cells (3sdl), so compare with a 1e-9 tolerance; the exact
        # sample_count pin above already fixes the voxel grid.
        org = [_f(info[f"origin[{i}]"]) for i in range(3)]
        dim = [_f(info[f"dimensions[{i}]"]) for i in range(3)]
        if any(abs(o) > 1e-9 for o in org) or any(abs(d - 1.0) > 1e-9 for d in dim):
            raise ValueError(f"{pid}/{name}: response is not the full unit cell (origin {org}, dimensions {dim})")
        if int(info["spacegroup_number"]) != int(pin["spacegroup"]):
            raise ValueError(f"{pid}/{name}: spacegroup differs from pin")
        for stat in ("min", "max", "mean", "sigma"):
            src = _f(info[f"{stat}_source"])
            if src != _f(pin[f"{key}_{stat}"]):
                raise ValueError(f"{pid}/{name}: {stat}_source {src!r} != pinned header {pin[key + '_' + stat]!r}")
            if _f(info[f"{stat}_sampled"]) != src:
                raise ValueError(f"{pid}/{name}: {stat}_sampled differs from {stat}_source at rate 1")
        if iq["min"] != _f(info["min_source"]) or iq["max"] != _f(info["max_source"]):
            raise ValueError(f"{pid}/{name}: IntervalQuantization bounds differ from map min/max")
        if iq["srcType"] != 32:
            raise ValueError(f"{pid}/{name}: IntervalQuantization srcType {iq['srcType']} != 32 (float32)")
        if len(codes) != nvox:
            raise ValueError(f"{pid}/{name}: {len(codes)} codes != product(sample_count) {nvox}")
        lo, hi = min(codes), max(codes)
        if hi > 254:
            raise ValueError(f"{pid}/{name}: code {hi} outside 0..254 for numSteps=255")
        if lo != 0 or hi != 254:
            raise ValueError(f"{pid}/{name}: codes do not span the quantization interval ({lo}..{hi})")
        if len(set(codes)) < 32:
            raise ValueError(f"{pid}/{name}: degenerate map, only {len(set(codes))} distinct codes")
        digest = hashlib.sha256(codes).hexdigest()
        pinned = pin.get(f"{key}_codes_sha256", "-").strip()
        pinned = "" if pinned == "-" else pinned
        if pinned and pinned != digest:
            raise ValueError(f"{pid}/{name}: codes sha256 {digest} != pinned {pinned}")
        meta[key] = {
            "codes_sha256": digest, "code_min": lo, "code_max": hi,
            "sample_rate": 1, "sample_count": sc, "axis_order": ao,
            "spacegroup_number": int(info["spacegroup_number"]),
            "cell_size": [_f(info[f"spacegroup_cell_size[{i}]"]) for i in range(3)],
            "cell_angles": [_f(info[f"spacegroup_cell_angles[{i}]"]) for i in range(3)],
            "rho_min": _f(info["min_source"]), "rho_max": _f(info["max_source"]),
            "rho_mean": _f(info["mean_source"]), "rho_sigma": _f(info["sigma_source"]),
            "num_steps": iq["numSteps"], "src_type": iq["srcType"],
        }
    return meta


def main(argv: list[str]) -> int:
    if len(argv) != 6 or argv[1] != "check":
        print(__doc__, file=sys.stderr)
        return 2
    _, _, tsv, pid, resp, ledger = argv
    pins = {r["pdb_id"]: r for r in load_entries(tsv)}
    if pid not in pins:
        raise SystemExit(f"{pid} not in entries.tsv")
    try:
        meta = check_against_pin(decode_response(resp), pins[pid])
    except Exception as exc:  # noqa: BLE001
        print(f"INVALID {pid}: {exc}", file=sys.stderr)
        return 1
    with open(ledger, "a") as fh:
        fh.write(f"{pid}\t{meta['fofc2']['codes_sha256']}\t{meta['fofc']['codes_sha256']}\n")
    print(f"valid {pid} voxels={pins[pid]['voxels']} fofc2={meta['fofc2']['codes_sha256'][:12]} fofc={meta['fofc']['codes_sha256'][:12]}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
