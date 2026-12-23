#!/usr/bin/env python3
"""Build JEFF-4.0 neutron MF33 relative-covariance float64 samples.

Streams the 593 pinned `n_<Z>-<Sym>-<A>g.jeff` members of
JEFF40-Evaluations-Neutron-593.zip with zipfile (nothing is extracted), parses
File 33 with scripts/endf_mf33.py, and writes one little-endian IEEE-754
binary64 sample per evaluation file holding every kept relative covariance
element in stored MT / subsection / sub-subsection order.

Exclusions (in this order, all listed in ingest_stats.json):
  no_mf33              file has no MF33 section
  no_relative_values   MF33 present but only absolute / skipped LB forms
  below_min_values     fewer than MIN_VALUES kept values
  constant             fewer than 2 distinct stored values
  degenerate_fill      one stored value fills >= 99% of the stream (e.g. an
                       all-zero matrix with 1e-15 round-off entries)
  duplicate_stream     byte-identical to the stream of an earlier member
  near_duplicate_blocks  >= 90% of the kept values sit in NI LIST blocks whose
                       exact '<d' bytes already occur in an earlier KEPT member
                       (e.g. C-13 re-using C-12's MF33 minus one LIST)
"""
from __future__ import annotations

import argparse
import array
import collections
import concurrent.futures
import hashlib
import json
import os
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import endf_mf33  # noqa: E402

DATASET_ID = "nea_jeff40_neutron_mf33_relative_covariance_f64"
SERIES_ID = "jeff40_neutron_mf33_relative_covariance_f64"
MIN_VALUES = 100
DEGENERATE_MODE_SHARE = 0.99  # one stored value fills >= 99% of the stream
NEAR_DUP_SHARE = 0.9  # share of kept values in blocks already seen in kept members


class BlockRegistry:
    """Block hashes of previously kept members; first kept owner per hash."""

    def __init__(self) -> None:
        self.owner: dict[str, str] = {}

    def match(self, blocks: list[tuple[int, str]]) -> tuple[float, str | None]:
        total = sum(n for n, _ in blocks)
        per_owner: collections.Counter = collections.Counter()
        for n, h in blocks:
            if h in self.owner:
                per_owner[self.owner[h]] += n
        matched = sum(per_owner.values())
        share = matched / total if total else 0.0
        top = max(sorted(per_owner), key=lambda k: per_owner[k]) if per_owner else None
        return share, top

    def add(self, member: str, blocks: list[tuple[int, str]]) -> None:
        for _, h in blocks:
            self.owner.setdefault(h, member)


def load_members(path: Path) -> list[str]:
    names = [line.strip() for line in path.read_text(encoding="ascii").splitlines() if line.strip()]
    if names != sorted(names) or len(set(names)) != len(names):
        raise SystemExit("expected member list must be sorted and unique")
    return names


def parse_member(args: tuple[str, str]) -> dict:
    zip_path, member = args
    with zipfile.ZipFile(zip_path) as zf:
        info = zf.getinfo(member)
        with zf.open(info) as raw:
            try:
                res = endf_mf33.read_mf33(endf_mf33.iter_text_lines(raw))
            except endf_mf33.EndfError as exc:
                raise RuntimeError(f"FATAL {member}: {exc}") from None
    res["member"] = member
    res["member_crc32"] = f"{info.CRC:08x}"
    res["member_size"] = info.file_size
    values = res.pop("values")
    if not values:
        res["value_count"] = 0
        return res
    arr = array.array("d", values)
    if sys.byteorder != "little":
        arr.byteswap()
    payload = arr.tobytes()
    stored = array.array("d")
    stored.frombytes(payload)
    if sys.byteorder != "little":
        stored.byteswap()
    cells = collections.Counter(payload[i:i + 8] for i in range(0, len(payload), 8))
    res["payload"] = payload
    res["sha256"] = hashlib.sha256(payload).hexdigest()
    res["value_count"] = len(stored)
    res["zero_count"] = sum(1 for v in stored if v == 0.0)
    res["negative_count"] = sum(1 for v in stored if v < 0.0)
    res["abs_gt_10_count"] = sum(1 for v in stored if abs(v) > 10.0)
    res["distinct_count"] = len(cells)
    res["mode_count"] = max(cells.values())
    res["mode_share"] = round(res["mode_count"] / len(stored), 6)
    res["min"] = min(stored)
    res["max"] = max(stored)
    return res


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--zip", required=True)
    ap.add_argument("--members", required=True)
    ap.add_argument("--samples-dir", required=True)
    ap.add_argument("--index", required=True)
    ap.add_argument("--stats", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--jobs", type=int, default=min(8, os.cpu_count() or 1))
    a = ap.parse_args()

    zip_path = Path(a.zip)
    data_root = Path(a.data_root).resolve()
    members = load_members(Path(a.members))
    with zipfile.ZipFile(zip_path) as zf:
        names = sorted(zf.namelist())
    if names != members:
        raise SystemExit(f"zip members differ from pinned list: missing={sorted(set(members) - set(names))} "
                         f"extra={sorted(set(names) - set(members))}")

    series_dir = Path(a.samples_dir) / SERIES_ID
    series_dir.mkdir(parents=True, exist_ok=True)
    for old in series_dir.glob("*"):
        old.unlink()
    Path(a.index).parent.mkdir(parents=True, exist_ok=True)
    Path(a.stats).parent.mkdir(parents=True, exist_ok=True)

    rows: list[dict] = []
    excluded: list[dict] = []
    seen: dict[str, str] = {}
    registry = BlockRegistry()
    near_dup_shares: list[tuple[float, str, str | None]] = []
    lb_values_total: collections.Counter = collections.Counter()
    tot = collections.Counter()
    with concurrent.futures.ProcessPoolExecutor(a.jobs) as pool:
        for res in pool.map(parse_member, [(str(zip_path), m) for m in members], chunksize=4):
            m = res["member"]
            if not res["has_mf33"]:
                excluded.append({"member": m, "reason": "no_mf33"})
                continue
            meta = {"mat": res["mat"], "za": res["za"], "awr": res["awr"]}
            if res["value_count"] == 0:
                excluded.append({"member": m, "reason": "no_relative_values", "ni_by_lb": res["ni_by_lb"], **meta})
                print(f"exclude {m}: MF33 without relative LB=1/5/6 values ni_by_lb={res['ni_by_lb']}", flush=True)
                continue
            if res["value_count"] < MIN_VALUES:
                excluded.append({"member": m, "reason": "below_min_values", "value_count": res["value_count"], **meta})
                print(f"exclude {m}: only {res['value_count']} values", flush=True)
                continue
            if res["distinct_count"] < 2:
                excluded.append({"member": m, "reason": "constant", "value_count": res["value_count"], **meta})
                print(f"exclude {m}: constant stream", flush=True)
                continue
            if res["mode_count"] >= DEGENERATE_MODE_SHARE * res["value_count"]:
                excluded.append({"member": m, "reason": "degenerate_fill", "value_count": res["value_count"],
                                 "mode_share": res["mode_share"], "min": res["min"], "max": res["max"], **meta})
                print(f"exclude {m}: degenerate fill mode_share={res['mode_share']}", flush=True)
                continue
            if res["sha256"] in seen:
                excluded.append({"member": m, "reason": "duplicate_stream", "duplicate_of": seen[res["sha256"]], **meta})
                print(f"exclude {m}: identical MF33 stream to {seen[res['sha256']]}", flush=True)
                continue
            share, top = registry.match(res["blocks"])
            near_dup_shares.append((round(share, 6), m, top))
            if share >= NEAR_DUP_SHARE:
                excluded.append({"member": m, "reason": "near_duplicate_blocks", "duplicate_of": top,
                                 "duplicate_value_share": round(share, 6), "value_count": res["value_count"], **meta})
                print(f"exclude {m}: {share:.4f} of values in blocks already kept (mostly {top})", flush=True)
                continue
            seen[res["sha256"]] = m
            registry.add(m, res["blocks"])
            payload = res.pop("payload")
            out = series_dir / (m[: -len(".jeff")] + ".f64")
            out.write_bytes(payload)
            row = {
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": str(out.resolve().relative_to(data_root)),
                "numeric_kind": "float",
                "bit_width": 64,
                "float_format": "ieee754",
                "endianness": "little",
                "element_size_bytes": 8,
                "sample_size_bytes": len(payload),
                "value_count": res["value_count"],
                "source_member": m,
                "member_crc32": res["member_crc32"],
                "member_size": res["member_size"],
                **meta,
                "mts": res["mts"],
                "sections": res["sections"],
                "subsections": res["subsections"],
                "subsections_cross_material": res["subsections_cross_material"],
                "nc_subsubsections": res["nc_subsubsections"],
                "ni_by_lb": res["ni_by_lb"],
                "values_by_lb": res["values_by_lb"],
                "lb5_ls0": res["lb5_ls0"],
                "lb5_ls1": res["lb5_ls1"],
                "values_cross_material": res["values_cross_material"],
                "placeholder_nonzero": res["placeholder_nonzero"],
                "blank_fields": res["blank_fields"],
                "zero_count": res["zero_count"],
                "negative_count": res["negative_count"],
                "abs_gt_10_count": res["abs_gt_10_count"],
                "abs_ge_1e5_values": res["abs_ge_1e5_values"],
                "abs_ge_1e5_mts": res["abs_ge_1e5_mts"],
                "distinct_count": res["distinct_count"],
                "mode_share": res["mode_share"],
                "min": res["min"],
                "max": res["max"],
                "sha256": res["sha256"],
            }
            rows.append(row)
            for k in ("value_count", "zero_count", "negative_count", "abs_gt_10_count", "values_cross_material",
                      "subsections", "subsections_cross_material", "nc_subsubsections", "lb5_ls0", "lb5_ls1",
                      "placeholder_nonzero", "blank_fields", "abs_ge_1e5_values"):
                tot[k] += res[k]
            lb_values_total.update(res["values_by_lb"])
            print(f"keep {m}: MAT={res['mat']} MTs={len(res['mts'])} values={res['value_count']} "
                  f"zeros={res['zero_count']} mode_share={res['mode_share']} min={res['min']:.6g} max={res['max']:.6g} "
                  f"lb={res['values_by_lb']}", flush=True)

    with open(a.index, "w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    sizes = sorted(r["value_count"] for r in rows)
    agg = hashlib.sha256()
    for r in rows:
        agg.update(f"{r['source_member']} {r['sha256']}\n".encode())
    reasons = collections.Counter(e["reason"] for e in excluded)
    tv = tot["value_count"]
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "zip": zip_path.name,
        "members_considered": len(members),
        "sample_count": len(rows),
        "total_values": tv,
        "total_size_bytes": tv * 8,
        "min_values": sizes[0] if sizes else 0,
        "median_values": sizes[len(sizes) // 2] if sizes else 0,
        "max_values": sizes[-1] if sizes else 0,
        "samples_below_1000_values": sum(1 for s in sizes if s < 1000),
        "zero_fraction": tot["zero_count"] / tv if tv else None,
        "negative_fraction": tot["negative_count"] / tv if tv else None,
        "abs_gt_10_count": tot["abs_gt_10_count"],
        "abs_ge_1e5_count": tot["abs_ge_1e5_values"],
        "samples_with_abs_ge_1e5": sum(1 for r in rows if r["abs_ge_1e5_values"]),
        "cross_material_value_fraction": tot["values_cross_material"] / tv if tv else None,
        "samples_mode_share_ge_0p8": sum(1 for r in rows if r["mode_share"] >= 0.8),
        "values_by_lb": dict(sorted(lb_values_total.items())),
        "totals": dict(sorted(tot.items())),
        "excluded_by_reason": dict(sorted(reasons.items())),
        "excluded": excluded,
        "min_values_threshold": MIN_VALUES,
        "near_duplicate_share_threshold": NEAR_DUP_SHARE,
        "top_block_reuse_shares": [{"member": m, "share": sh, "most_from": t}
                                   for sh, m, t in sorted(near_dup_shares, reverse=True)[:10]],
        "aggregate_sha256": agg.hexdigest(),
    }
    Path(a.stats).write_text(json.dumps(stats, indent=1, sort_keys=True), encoding="utf-8")
    print(json.dumps({k: v for k, v in stats.items() if k != "excluded"}, sort_keys=True))
    if not rows:
        raise SystemExit("no samples emitted")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
