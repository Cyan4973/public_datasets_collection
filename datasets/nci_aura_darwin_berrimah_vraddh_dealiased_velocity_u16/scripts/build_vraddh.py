#!/usr/bin/env python3
"""Build one little-endian uint16 VRADDH sample per pinned AU63 volume that
passes the deterministic selection rule (local files only), plus the sample
index and a selection log.

Selection (applied in volumes.tsv order, identically re-applied by verify):
  1. regime: the 13-sweep signature EXPECTED_SIG and VRADDH coding
     gain 0.1 / offset -300 / nodata 0 / undetect 1 (else dropped: 'regime');
  2. fill: undetect (code 1) share <= MAX_UNDETECT_SHARE (else 'fill');
  3. degeneracy: >= MIN_DISTINCT distinct codes (else 'degenerate');
  4. spacing: at least MIN_GAP after the previously kept volume (else
     'adjacent'; discover.py already pins picks >= 3 h apart, so this is a
     guard that should never fire).
The regime rule includes the round-era ODIM writer variant (root
how/monitoring_calibration present, dataset1..9 VRADDH codes on the round
lattice; see vraddh.py).
Structural decode errors are fatal."""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from pins import read_volumes  # noqa: E402
from vraddh import VALUES_PER_VOLUME, RegimeMismatch, code_stats, extract_volume  # noqa: E402
from zipentry import inflate_entry  # noqa: E402

DATASET_ID = "nci_aura_darwin_berrimah_vraddh_dealiased_velocity_u16"
SERIES_ID = "au63_pvol_vraddh_codes_u16"
MAX_UNDETECT_SHARE = 0.70
MIN_DISTINCT = 200
MIN_GAP = dt.timedelta(hours=3)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--volumes", type=Path, required=True)
    ap.add_argument("--downloads", type=Path, required=True)
    ap.add_argument("--data-root", type=Path, required=True)
    args = ap.parse_args()

    out_dir = args.data_root / "samples" / DATASET_ID / SERIES_ID
    index_dir = args.data_root / "index" / DATASET_ID
    filt_dir = args.data_root / "filtered" / DATASET_ID
    for d in (out_dir, index_dir, filt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*.u16"):
        stale.unlink()

    rows = []
    log = []
    last_kept = None
    for v in read_volumes(args.volumes):
        src = args.downloads / v["local_name"]
        if not src.is_file() or src.stat().st_size != v["entry_size"]:
            raise SystemExit(f"missing or wrong-size download {src}")
        raw = inflate_entry(src.read_bytes(), v["member"], v["data_rel"], v["compressed_size"],
                            v["uncompressed_size"], v["crc32"])
        stamp = v["member"][3:18]  # YYYYMMDD_HHMMSS
        try:
            payload, meta = extract_volume(raw)
        except RegimeMismatch as exc:
            _p, meta = extract_volume(raw, check_regime=False)
            log.append({"member": v["member"], "decision": "drop", "reason": "regime",
                        "detail": str(exc)[:300], "sw_version": meta["sw_version"]})
            print(f"{stamp} DROP regime: {str(exc)[:120]}")
            continue
        if f"{meta['date']}_{meta['time']}" != stamp:
            raise SystemExit(f"{v['member']}: root what date/time {meta['date']}_{meta['time']} != member name")
        if len(payload) != 2 * VALUES_PER_VOLUME:
            raise SystemExit(f"{v['member']}: {len(payload) // 2} values != {VALUES_PER_VOLUME}")
        st = code_stats(payload)
        entry = {"member": v["member"], "sw_version": meta["sw_version"],
                 "undetect_share": round(st["undetect_share"], 6), "distinct_codes": st["distinct_codes"]}
        if st["undetect_share"] > MAX_UNDETECT_SHARE:
            log.append({**entry, "decision": "drop", "reason": "fill"})
            print(f"{stamp} DROP fill: undetect share {st['undetect_share']:.4f} > {MAX_UNDETECT_SHARE}")
            continue
        if st["distinct_codes"] < MIN_DISTINCT:
            log.append({**entry, "decision": "drop", "reason": "degenerate"})
            print(f"{stamp} DROP degenerate: {st['distinct_codes']} distinct codes")
            continue
        t = dt.datetime.strptime(stamp, "%Y%m%d_%H%M%S")
        if last_kept is not None and t - last_kept < MIN_GAP:
            log.append({**entry, "decision": "drop", "reason": "adjacent"})
            print(f"{stamp} DROP adjacent: {t - last_kept} after the previous kept volume")
            continue
        last_kept = t
        rel = Path("samples") / DATASET_ID / SERIES_ID / f"au63_{stamp}_vraddh.u16"
        (args.data_root / rel).write_bytes(payload)
        sha = hashlib.sha256(payload).hexdigest()
        log.append({**entry, "decision": "keep", "reason": ""})
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(rel),
            "numeric_kind": "uint",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(payload),
            "value_count": len(payload) // 2,
            "source_url": f"https://thredds.nci.org.au/thredds/fileServer/{v['zip_path']}",
            "source_member": v["member"],
            "volume_time_utc": stamp,
            "sw_version": meta["sw_version"],
            "writer_variant": "round_era_monitoring",
            "sweeps": [list(s) + [m] for s, m in zip(meta["signature"], meta["moments"])],
            "undetect_count": st["undetect_count"],
            "undetect_share": round(st["undetect_share"], 6),
            "nodata_count": st["nodata_count"],
            "mode_share": round(st["mode_share"], 6),
            "distinct_codes": st["distinct_codes"],
            "min": st["min"],
            "max": st["max"],
            "min_valid": st["min_valid"],
            "sha256": sha,
        })
        print(f"{stamp} keep values={st['value_count']} undetect={st['undetect_share']:.4f} "
              f"nodata={st['nodata_count']} distinct={st['distinct_codes']} "
              f"valid_range={st['min_valid']}..{st['max']}")

    with open(index_dir / "samples.jsonl", "w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    (filt_dir / "selection.json").write_text(json.dumps(log, indent=1) + "\n")
    total = sum(r["sample_size_bytes"] for r in rows)
    drops = {}
    for e in log:
        if e["decision"] == "drop":
            drops[e["reason"]] = drops.get(e["reason"], 0) + 1
    print(f"pinned={len(log)} samples={len(rows)} dropped={drops} total_bytes={total} values={total // 2}")
    if not rows:
        raise SystemExit("no volume passed the selection rule")


if __name__ == "__main__":
    main()
