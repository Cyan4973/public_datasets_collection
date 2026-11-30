"""Independent verification of the MOLA AEDR first-channel energy samples.

Re-decodes every selected download with its own parser (does not import
aedr.py), re-applies the same packet and day rules, and checks the emitted
samples, index rows and manifest totals.
"""
from __future__ import annotations

import collections
import hashlib
import json
import re
import sys
from pathlib import Path

DATASET_ID = "nasa_pds_mgs_mola_aedr_shot_energy_u8"
SERIES_ID = "mola_aedr_first_channel_energy_u8"
REC = 1230


def redecode(data: bytes):
    if len(data) % REC:
        raise SystemExit("file size not a multiple of 1230")
    m = re.search(rb"LABEL_RECORDS\s*=\s*(\d+)", data[: 4 * REC])
    if not data.startswith(b"CCSD") or not m:
        raise SystemExit("no attached label")
    first = int(m.group(1))
    mv = memoryview(data)
    energies = bytearray()
    kept = 0
    last = -1
    within = across = nw = na = 0
    for start in range(first * REC, len(data), REC):
        p = mv[start : start + REC]
        if p[161] != 0 or p[151] != 0x23 or p[154] != 0x04 or p[155] != 0x31:
            continue
        frames = [p[292 + 134 * f : 292 + 134 * (f + 1)] for f in range(7)]
        if any(min(fr[80:100]) < 40 or max(fr[80:100]) > 220 for fr in frames):
            continue
        t = int.from_bytes(p[156:160], "big")
        if t <= last:
            continue
        last = t
        kept += 1
        for fr in frames:
            energies += bytes(fr[2:80:4])
        if kept % 20 == 1:
            for fr in frames:
                rng = [fr[4 * s] << 8 | fr[4 * s + 1] for s in range(20)]
                for k in range(19):
                    if rng[k] and rng[k + 1]:
                        d = abs((rng[k + 1] - rng[k] + 32768) % 65536 - 32768)
                        if d < 200:
                            if k % 2 == 0:
                                within += d; nw += 1
                            else:
                                across += d; na += 1
    ratio = (across / na) / (within / nw) if nw and na and within else 0.0
    return bytes(energies), kept, ratio


def main() -> None:
    data_dir, recipe_dir = Path(sys.argv[1]), Path(sys.argv[2])
    dl = data_dir / "downloads" / DATASET_ID / "data"
    index_path = data_dir / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(l) for l in index_path.read_text().splitlines() if l.strip()]
    by_file = {r["source_file"]: r for r in rows}
    if len(by_file) != len(rows):
        raise SystemExit("duplicate source files in index")
    selection = [l.split("\t") for l in (recipe_dir / "selection.tsv").read_text().splitlines()[1:]]
    sel_files = {s[0] for s in selection}
    if not set(by_file) <= sel_files:
        raise SystemExit("index references files outside selection.tsv")

    errors = []
    kept_days = 0
    for row in selection:
        file, day = row[0], row[1]
        energies, kept, ratio = redecode((dl / file).read_bytes())
        n = len(energies)
        s255 = energies.count(255) / n if n else 1.0
        s0 = energies.count(0) / n if n else 1.0
        passes = n > 0 and s255 <= 0.50 and s0 <= 0.20 and kept >= 3000
        if not (0.85 <= ratio <= 1.20):
            errors.append(f"{file}: shot-order ratio {ratio:.3f} outside [0.85, 1.20]")
        r = by_file.get(file)
        if passes != (r is not None):
            errors.append(f"{file}: day rule {passes} but index presence {r is not None}")
            continue
        if r is None:
            print(f"{file} rejected by day rule share_255={s255:.4f} share_0={s0:.4f} kept_packets={kept}")
            continue
        kept_days += 1
        sample = data_dir / r["sample_path"]
        blob = sample.read_bytes()
        if blob != energies:
            errors.append(f"{file}: sample bytes differ from independent re-decode")
        expect = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint",
                  "bit_width": 8, "endianness": "little", "element_size_bytes": 1,
                  "sample_size_bytes": len(blob), "value_count": len(blob), "utc_day": day,
                  "min": min(blob), "max": max(blob), "sha256": hashlib.sha256(blob).hexdigest()}
        for k, v in expect.items():
            if r.get(k) != v:
                errors.append(f"{file}: index {k}={r.get(k)} expected {v}")
        c = collections.Counter(blob)
        mode, mode_n = c.most_common(1)[0]
        if len(c) < 64 or len(blob) < 1000:
            errors.append(f"{file}: degenerate sample distinct={len(c)} values={len(blob)}")
        # Shares excluding the two code extremes: the measured-energy body must be spread.
        body = len(blob) - c[255] - c[0]
        body_mode = max(v for k, v in c.items() if k not in (0, 255)) if body else 0
        if body < 0.45 * len(blob) or body_mode > 0.10 * body:
            errors.append(f"{file}: measured-energy body too thin or concentrated")
        print(f"{file} day={day} values={len(blob)} mode={mode} mode_share={mode_n / len(blob):.4f} "
              f"share_255={s255:.4f} share_0={s0:.4f} distinct={len(c)} ratio={ratio:.3f}")

    manifest = (recipe_dir / "manifest.toml").read_text()
    total = sum(r["sample_size_bytes"] for r in rows)
    mc = re.search(r"(?m)^sample_count\s*=\s*(\d+)", manifest)
    mt = re.search(r"(?m)^total_size_bytes\s*=\s*(\d+)", manifest)
    if not mc or int(mc.group(1)) != len(rows):
        errors.append(f"manifest sample_count {mc and mc.group(1)} != {len(rows)}")
    if not mt or int(mt.group(1)) != total:
        errors.append(f"manifest total_size_bytes {mt and mt.group(1)} != {total}")
    on_disk = sorted(p.name for p in (data_dir / "samples" / DATASET_ID / SERIES_ID).iterdir())
    if on_disk != sorted(Path(r["sample_path"]).name for r in rows):
        errors.append("sample directory contents differ from index")
    if len(rows) < 20:
        errors.append(f"too few samples: {len(rows)}")
    if errors:
        print("\n".join(errors), file=sys.stderr)
        raise SystemExit(f"verify FAILED with {len(errors)} errors")
    print(f"verify ok samples={len(rows)} total_bytes={total} kept_days={kept_days}/{len(selection)}")


if __name__ == "__main__":
    main()
