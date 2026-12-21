#!/usr/bin/env python3
"""Build XRISM Resolve pulse-record samples from the downloaded gzip prefixes.

Usage: build.py <recipe_dir> <data_root>
One sample = one EVENTS row's PULSEREC field (1040 int16, big-endian in FITS),
written little-endian; the first N_KEEP keepable complete rows per observation.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import xrism_pxpr as X  # noqa: E402

DATASET_ID = "heasarc_xrism_resolve_pulse_record_adc_i16"
SERIES_ID = "xrism_resolve_pulserec_i16"
N_KEEP = 800
ITYPE_NAMES = {0: "Hp", 1: "Mp", 2: "Ms", 3: "Lp", 4: "Ls"}


def main() -> int:
    recipe, root = Path(sys.argv[1]), Path(sys.argv[2])
    dl = root / "downloads" / DATASET_ID
    sdir = root / "samples" / DATASET_ID / SERIES_ID
    idir = root / "index" / DATASET_ID
    fdir = root / "filtered" / DATASET_ID
    if sdir.exists():
        shutil.rmtree(sdir)
    sdir.mkdir(parents=True)
    idir.mkdir(parents=True, exist_ok=True)
    fdir.mkdir(parents=True, exist_ok=True)

    sources = [l.split("\t") for l in (recipe / "sources.tsv").read_text().splitlines()[1:] if l.strip()]
    index_rows, sel_rows = [], []
    total_bytes = 0
    itype_counts: dict[str, int] = {}
    gmin, gmax = 32767, -32768
    for obsid, _obs_path, _file, _size, _lm in sources:
        path = dl / f"{obsid}_pxpr_prefix.evt.gz"
        if not path.is_file():
            print(f"FATAL: missing download {path}")
            return 1
        buf = X.gunzip_prefix(path.read_bytes())
        h0, h1, kept, rejects, scanned, complete = X.select(buf, N_KEEP)
        if len(kept) < N_KEEP:
            print(f"FATAL: obsid {obsid}: only {len(kept)} keepable rows (< {N_KEEP})")
            return 1
        if str(h0.get("OBS_ID", obsid)) != obsid:
            print(f"FATAL: obsid {obsid}: header OBS_ID {h0.get('OBS_ID')!r}")
            return 1
        odir = sdir / obsid
        odir.mkdir()
        hsh = hashlib.sha256()
        for r, f, le in kept:
            name = f"{obsid}_r{r:07d}.i16"
            (odir / name).write_bytes(le)
            hsh.update(le)
            vals = memoryview(le).cast("h")
            mn, mx = min(vals), max(vals)
            gmin, gmax = min(gmin, mn), max(gmax, mx)
            it = ITYPE_NAMES[f["itype"]]
            itype_counts[it] = itype_counts.get(it, 0) + 1
            index_rows.append({
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{obsid}/{name}",
                "numeric_kind": "int",
                "bit_width": 16,
                "endianness": "little",
                "element_size_bytes": 2,
                "sample_size_bytes": len(le),
                "value_count": X.PULSEREC_LEN,
                "obsid": obsid,
                "source_row": r,
                "itype": it,
                "pixel": f["pixel"],
                "min": mn,
                "max": mx,
                "sha256": hashlib.sha256(le).hexdigest(),
            })
            total_bytes += len(le)
        sel_rows.append([obsid, str(h1.get("NAXIS2")), str(complete), str(scanned), str(len(kept)),
                         str(kept[0][0]), str(kept[-1][0]), json.dumps(rejects, sort_keys=True),
                         str(h1.get("PROCVER", h0.get("PROCVER", ""))), str(h0.get("OBJECT", "")).replace("\t", " "),
                         str(h0.get("DATE-OBS", "")), hsh.hexdigest()])
        print(f"obsid={obsid} object={h0.get('OBJECT', '')!r} complete={complete} scanned={scanned} "
              f"kept={len(kept)} rejects={rejects}")

    with open(idir / "samples.jsonl", "w") as f:
        for row in index_rows:
            f.write(json.dumps(row, sort_keys=True) + "\n")
    with open(fdir / "selection.tsv", "w") as f:
        f.write("obsid\tnaxis2\tcomplete_rows_in_prefix\trows_scanned\trows_kept\tfirst_kept_row\tlast_kept_row\t"
                "rejects\tprocver\tobject\tdate_obs\tkept_le_sha256\n")
        for r in sel_rows:
            f.write("\t".join(r) + "\n")
    print(f"samples={len(index_rows)} bytes={total_bytes} observations={len(sel_rows)} "
          f"itype_counts={itype_counts} min={gmin} max={gmax}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
