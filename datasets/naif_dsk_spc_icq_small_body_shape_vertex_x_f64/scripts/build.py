"""Build vertex-X samples from the pinned, locally downloaded DSK files."""
from __future__ import annotations

import argparse
from array import array
import hashlib
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import das_dsk  # noqa: E402
import dsk_check  # noqa: E402

DATASET_ID = "naif_dsk_spc_icq_small_body_shape_vertex_x_f64"
SERIES = "dsk_spc_icq_vertex_x_km_f64"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sources", required=True)
    ap.add_argument("--data-dir", required=True)
    args = ap.parse_args()
    data = Path(args.data_dir).resolve()
    downloads = data / "downloads" / DATASET_ID
    out_dir = data / "samples" / DATASET_ID / SERIES
    index_dir = data / "index" / DATASET_ID
    filtered = data / "filtered" / DATASET_ID
    rows = dsk_check.load_sources(args.sources)

    recorded = {}
    sums = downloads / "checksums.sha256"
    if not sums.is_file():
        raise SystemExit(f"missing {sums}: run download.sh first")
    for line in sums.read_text(encoding="utf-8").splitlines():
        digest, name = line.split(None, 1)
        recorded[name.strip()] = digest

    out_dir.mkdir(parents=True, exist_ok=True)
    index_dir.mkdir(parents=True, exist_ok=True)
    filtered.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*.bin"):
        stale.unlink()

    index_rows = []
    per_file = []
    for row in rows:
        name = row["file_name"]
        path = downloads / name
        if not path.is_file():
            raise SystemExit(f"missing download {path}")
        digest = sha256_file(path)
        pin = row["sha256"].strip()
        if pin and digest != pin:
            raise SystemExit(f"{name}: sha256 {digest} != pinned {pin}")
        if recorded.get(name) != digest:
            raise SystemExit(f"{name}: sha256 differs from download.sh record")
        try:
            seg, verts, stats = dsk_check.full_check(row, path)
        except das_dsk.DasError as exc:
            raise SystemExit(f"{name}: invalid DSK: {exc}")
        xs = verts[0::3]
        del verts
        if sys.byteorder != "little":
            xs.byteswap()
        payload = xs.tobytes()
        if sys.byteorder != "little":
            xs.byteswap()
        stem = name[: -len(".bds")]
        rel = f"samples/{DATASET_ID}/{SERIES}/{stem}.bin"
        (data / rel).write_bytes(payload)
        # min/max from the stored float64 values
        stored = array("d")
        stored.frombytes(payload)
        if sys.byteorder != "little":
            stored.byteswap()
        lo, hi = min(stored), max(stored)
        if lo == hi:
            raise SystemExit(f"{name}: constant X")
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES,
            "sample_path": rel,
            "numeric_kind": "float",
            "bit_width": 64,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(payload),
            "value_count": len(stored),
            "shape": [len(stored)],
            "role": "primary",
            "min": lo,
            "max": hi,
            "body": row["body"],
            "mission": row["mission"],
            "icq_q": int(row["q"]),
            "naif_center_id": seg.center_id,
            "naif_surface_id": seg.surface_id,
            "source_file": name,
            "source_sha256": digest,
            "source_binary_format": seg.das.format,
            "sample_sha256": hashlib.sha256(payload).hexdigest(),
        })
        per_file.append({"file": name, "body": row["body"], "q": int(row["q"]), "sha256": digest, **stats})
        ax = stats["axes"]["x"]
        print(f"built {rel} values={len(stored)} min={lo} max={hi} "
              f"lattice5_exact={ax['lattice5_exact_rate']:.5f} within2ulp={ax['lattice5_within_2ulp_rate']:.6f} "
              f"f32={ax['float32_exact_rate']:.5f}")

    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as handle:
        for r in index_rows:
            handle.write(json.dumps(r, sort_keys=True) + "\n")
    total_values = sum(r["value_count"] for r in index_rows)
    total_bytes = sum(r["sample_size_bytes"] for r in index_rows)
    (filtered / "file_stats.json").write_text(json.dumps({
        "dataset_id": DATASET_ID,
        "primary_sample_count": len(index_rows),
        "primary_value_count": total_values,
        "primary_sample_bytes": total_bytes,
        "files": per_file,
    }, indent=1) + "\n", encoding="utf-8")
    print(f"samples={len(index_rows)} primary_values={total_values} primary_bytes={total_bytes}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
