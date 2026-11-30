"""Build uint8 first-channel received pulse energy samples from MOLA AEDR files."""
from __future__ import annotations

import hashlib
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import aedr  # noqa: E402

DATASET_ID = "nasa_pds_mgs_mola_aedr_shot_energy_u8"
SERIES_ID = "mola_aedr_first_channel_energy_u8"


def main() -> None:
    data_dir = Path(sys.argv[1])
    recipe_dir = Path(sys.argv[2])
    dl = data_dir / "downloads" / DATASET_ID / "data"
    out_dir = data_dir / "samples" / DATASET_ID / SERIES_ID
    index_dir = data_dir / "index" / DATASET_ID
    filt_dir = data_dir / "filtered" / DATASET_ID
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    index_dir.mkdir(parents=True, exist_ok=True)
    filt_dir.mkdir(parents=True, exist_ok=True)

    selection = [l.split("\t") for l in (recipe_dir / "selection.tsv").read_text().splitlines()[1:]]
    rows, days = [], []
    for row in selection:
        file, day = row[0], row[1]
        path = dl / file
        if not path.is_file():
            raise SystemExit(f"missing download {path}; run download.sh first")
        data = path.read_bytes()
        label, energies, stats, probe = aedr.decode_file(data)
        if label["PRODUCT_ID"] != f"MOLA-{file}" or label["MISSION_PHASE_NAME"] != "MAPPING":
            raise SystemExit(f"{file}: unexpected label {label}")
        ok, shares = aedr.day_rule(energies, stats["kept_packets"])
        within, across, npairs = aedr.pair_order_stats(probe)
        ratio = across / within if within else 0.0
        rec = {"file": file, "utc_day": day, **stats, **shares, "values": len(energies),
               "pair_step_within": round(within, 4), "pair_step_across": round(across, 4),
               "pair_step_ratio": round(ratio, 4), "kept": ok}
        days.append(rec)
        print(f"{file} day={day} kept_packets={stats['kept_packets']} values={len(energies)} "
              f"share_255={shares['share_255']} share_0={shares['share_0']} ratio={ratio:.3f} "
              f"{'KEEP' if ok else 'REJECT'}")
        if not (0.85 <= ratio <= 1.20):
            raise SystemExit(f"{file}: shot order check failed (ratio {ratio:.3f})")
        if not ok:
            continue
        name = f"{file.split('.')[0].lower()}_{day}.u8"
        (out_dir / name).write_bytes(energies)
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(energies),
            "value_count": len(energies),
            "source_file": file,
            "utc_day": day,
            "kept_packets": stats["kept_packets"],
            "share_255": shares["share_255"],
            "share_0": shares["share_0"],
            "min": min(energies),
            "max": max(energies),
            "sha256": hashlib.sha256(energies).hexdigest(),
        })
    with open(index_dir / "samples.jsonl", "w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    total = sum(r["sample_size_bytes"] for r in rows)
    summary = {"dataset_id": DATASET_ID, "selected_days": len(selection), "kept_days": len(rows),
               "rejected_days": [d["file"] for d in days if not d["kept"]],
               "total_values": total, "days": days}
    (filt_dir / "build_stats.json").write_text(json.dumps(summary, indent=1) + "\n")
    if len(rows) < 20:
        raise SystemExit(f"only {len(rows)} days passed the day rule")
    print(f"samples={len(rows)} rejected={len(selection) - len(rows)} total_bytes={total}")


if __name__ == "__main__":
    main()
