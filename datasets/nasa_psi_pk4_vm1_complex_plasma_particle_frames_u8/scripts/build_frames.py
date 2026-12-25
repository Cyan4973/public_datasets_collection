#!/usr/bin/env python3
"""Screen the downloaded PK-4 VM1 probe frames and emit the kept ones.

Local files only. For every clip of scripts/selection.tsv:
  - re-validate the header and re-derive the 8 probe positions from the local
    'indx'/'ix00' chunks (scripts/pk4avi.py, same code as download.sh)
  - read each probe '00db' chunk, check id/size, strip the 8-byte chunk header
  - crop the in-band acquisition record: the first 24 bytes of the last
    stored row (stored row 479 = top image row, payload bytes 766,400-766,423)
    are three little-endian uint64 words written by the acquisition software
    (timer frequency ~1.4963e9, performance counter, 125 MHz-class counter),
    not pixels. Only stored rows 0-478 (payload[0:766400], 1600x479) are kept
    and every statistic below is computed on them.
  - screen: a probe passes when (a) at least MIN_BRIGHT (1,000) of its 766,400
    pixels have grey code >= LEVEL (40), i.e. the laser-sheet-lit particle
    cloud is in view (idle frames: two-level 9/10 dark floor), AND (b) the
    largest 4-connected region of pixels >= GLARE_LEVEL (128) has at most
    MAX_BLOB (1,000) pixels, which rejects frames dominated by one saturated
    reflection/glare blob instead of a particle cloud, AND (c) there are at
    least MIN_PARTICLES (30) 4-connected regions of pixels >= LEVEL (40) with
    >= 3 pixels each (a resolved particle population), which rejects frames
    whose bright pixels are one diffuse unsaturated glow
  - keep at most MAX_PER_CLIP (2) passing probes per clip: the first and the
    last passing probe in time order (maximal separation within the clip)
  - fail if two kept frames have a mean absolute difference below MIN_MAD
    (0.45 grey levels) on the fixed subsample px[::97]
Kept frames are written byte-for-byte as stored (rows bottom-up, as in the
positive-biHeight DIB), one 766,400-byte uint8 sample per frame.
"""
import hashlib
import importlib.util
import json
import os
import re
import struct
import sys

DATASET_ID = "nasa_psi_pk4_vm1_complex_plasma_particle_frames_u8"
SERIES_ID = "vm1_grey_u8"
W, H_STORED, NPROBE = 1600, 480, 8
H = 479                      # stored rows 0..478; row 479 starts with the record
CROP = W * H                 # 766,400
LEVEL, MIN_BRIGHT, MAX_PER_CLIP = 40, 1000, 2
GLARE_LEVEL, MAX_BLOB = 128, 1000
MIN_DISTINCT = 32
MIN_MAD, MAD_STEP = 0.45, 97
MIN_PARTICLES, PARTICLE_MIN_PX = 30, 3
RUN_RE = re.compile(rb"[\x80-\xff]+")     # pixels >= 128
RUN40_RE = re.compile(rb"[\x28-\xff]+")   # pixels >= 40


def regions(px, run_re):
    """Sizes of the 4-connected regions of pixels matched by run_re: union-find over row runs."""
    parent, size = [], []
    prev = []  # (start, end, label) runs of the previous row, end exclusive

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    for y in range(H):
        base = y * W
        cur = []
        j = 0
        for m in run_re.finditer(px, base, base + W):
            a, b = m.start() - base, m.end() - base
            lab = len(parent)
            parent.append(lab)
            size.append(b - a)
            while j < len(prev) and prev[j][1] <= a:
                j += 1
            k = j
            while k < len(prev) and prev[k][0] < b:
                ra, rb = find(lab), find(prev[k][2])
                if ra != rb:
                    if size[ra] < size[rb]:
                        ra, rb = rb, ra
                    parent[rb] = ra
                    size[ra] += size[rb]
                k += 1
            cur.append((a, b, lab))
        prev = cur
    return [size[i] for i in range(len(parent)) if parent[i] == i]


def largest_blob(px):
    return max(regions(px, RUN_RE), default=0)


def particle_count(px):
    return sum(1 for n in regions(px, RUN40_RE) if n >= PARTICLE_MIN_PX)


def main():
    recipe, data_root = sys.argv[1], sys.argv[2]
    spec = importlib.util.spec_from_file_location("pk4avi", os.path.join(recipe, "scripts", "pk4avi.py"))
    pk = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(pk)
    dl = os.path.join(data_root, "downloads", DATASET_ID)
    sdir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    idir = os.path.join(data_root, "index", DATASET_ID)
    fdir = os.path.join(data_root, "filtered", DATASET_ID)
    for d in (sdir, idir, fdir):
        os.makedirs(d, exist_ok=True)
    for f in os.listdir(sdir):
        if f.endswith(".bin"):
            os.remove(os.path.join(sdir, f))
    sel = open(os.path.join(recipe, "scripts", "selection.tsv"), encoding="utf-8").read().splitlines()
    head = sel[0].split("\t")
    dark = bytes(range(LEVEL))
    rows, screen = [], []
    seen = {}
    subs = []
    per_campaign = {}
    total_bytes = 0
    for ln in sel[1:]:
        if not ln.strip():
            continue
        r = dict(zip(head, ln.split("\t")))
        cdir = os.path.join(dl, r["clip_id"])
        hdr = open(os.path.join(cdir, "hdr.bin"), "rb").read()
        kind, items, info = pk.plan(hdr, os.path.join(cdir, "ix"), W, H_STORED, NPROBE)
        if kind != "FRAME" or len(items) != NPROBE:
            raise SystemExit("FATAL: %s: probe plan incomplete (%s)" % (r["clip_id"], kind))
        if info["bi_height"] <= 0:
            raise SystemExit("FATAL: %s: top-down DIB, row order would differ" % r["clip_id"])
        passing = []
        for probe, fi, off, n in items:
            chunk = open(os.path.join(cdir, "fr", "f%07d.chunk" % fi), "rb").read()
            payload = pk.check_chunk(chunk, W, H_STORED)
            word0 = struct.unpack_from("<Q", payload, CROP)[0]
            if not 1_490_000_000 <= word0 <= 1_500_000_000:
                raise SystemExit("FATAL: %s frame %d: record word0 %d outside [1.49e9, 1.50e9]" % (r["clip_id"], fi, word0))
            px = payload[:CROP]
            bright = len(px.translate(None, dark))
            distinct = len(set(px))
            blob = largest_blob(px)
            parts = particle_count(px)
            ok_a = bright >= MIN_BRIGHT
            ok_b = blob <= MAX_BLOB
            ok_c = parts >= MIN_PARTICLES
            ok = ok_a and ok_b and ok_c
            screen.append([r["clip_id"], r["campaign"], r["run"], probe, fi, bright, distinct, blob, parts,
                           int(ok_a), int(ok_b), int(ok_c), int(ok), 0])
            if ok:
                passing.append((probe, fi, px, bright, distinct, blob, parts, len(screen) - 1))
        keep = passing if len(passing) <= MAX_PER_CLIP else [passing[0], passing[-1]]
        for probe, fi, px, bright, distinct, blob, parts, si in keep:
            if min(px) == max(px) or distinct < MIN_DISTINCT:
                raise SystemExit("FATAL: %s frame %d degenerate (distinct %d)" % (r["clip_id"], fi, distinct))
            sha = hashlib.sha256(px).hexdigest()
            if sha in seen:
                raise SystemExit("FATAL: %s frame %d duplicates %s" % (r["clip_id"], fi, seen[sha]))
            seen[sha] = "%s/%d" % (r["clip_id"], fi)
            name = "%s_%s_%s_f%07d.bin" % (r["campaign"], r["run"], r["clip_id"], fi)
            with open(os.path.join(sdir, name), "wb") as o:
                o.write(px)
            screen[si][13] = 1
            subs.append((name, px[::MAD_STEP]))
            total_bytes += len(px)
            per_campaign[r["campaign"]] = per_campaign.get(r["campaign"], 0) + 1
            rows.append({
                "dataset_id": DATASET_ID, "series_id": SERIES_ID,
                "sample_path": os.path.join("samples", DATASET_ID, SERIES_ID, name),
                "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
                "element_size_bytes": 1, "sample_size_bytes": len(px), "value_count": len(px),
                "width": W, "height": H, "row_order": "bottom_up_as_stored",
                "stored_rows_kept": "0-478 (row 479 holds the 24-byte acquisition record)",
                "clip_id": r["clip_id"], "campaign": r["campaign"], "run": r["run"],
                "source_key": r["key"], "source_etag": r["etag"],
                "frame_index": fi, "probe": probe, "clip_total_frames": info["total_frames"],
                "chunk_offset": off, "pixels_ge_40": bright, "distinct_values": distinct,
                "largest_region_ge_128": blob, "particle_regions_ge_40": parts,
                "min": min(px), "max": max(px), "sha256": sha,
            })
    min_pair = (1e9, None, None)
    for i in range(len(subs)):
        a = subs[i][1]
        for j in range(i + 1, len(subs)):
            b = subs[j][1]
            mad = sum(abs(x - y) for x, y in zip(a, b)) / len(a)
            if mad < min_pair[0]:
                min_pair = (mad, subs[i][0], subs[j][0])
    if min_pair[0] < MIN_MAD:
        raise SystemExit("FATAL: near-duplicate frames %s / %s (MAD %.3f)" % (min_pair[1], min_pair[2], min_pair[0]))
    with open(os.path.join(idir, "samples.jsonl"), "w", encoding="utf-8") as o:
        for row in rows:
            o.write(json.dumps(row, sort_keys=True) + "\n")
    with open(os.path.join(fdir, "screen.tsv"), "w", encoding="utf-8") as o:
        o.write("clip_id\tcampaign\trun\tprobe\tframe_index\tpixels_ge_40\tdistinct_values\tlargest_region_ge_128\tparticle_regions_ge_40\tpass_a_bright\tpass_b_glare\tpass_c_particles\tpassed\tkept\n")
        for s in screen:
            o.write("\t".join(map(str, s)) + "\n")
    nclips = len(sel) - 1
    clips_kept = len({r["clip_id"] for r in rows})
    passed = sum(s[12] for s in screen)
    fail_a = sum(1 for s in screen if not s[9])
    fail_b_only = sum(1 for s in screen if s[9] and not s[10] and s[11])
    fail_c_only = sum(1 for s in screen if s[9] and s[10] and not s[11])
    fail_bc = sum(1 for s in screen if s[9] and not s[10] and not s[11])
    kept_parts = sorted(r["particle_regions_ge_40"] for r in rows)
    kept_bright = sorted(r["pixels_ge_40"] for r in rows)
    kept_blob = sorted(r["largest_region_ge_128"] for r in rows)
    summary = {
        "clips": nclips, "probes": len(screen), "probes_passed": passed,
        "probes_failing_a_bright": fail_a, "probes_failing_only_b_glare": fail_b_only,
        "probes_failing_only_c_particles": fail_c_only, "probes_failing_b_and_c": fail_bc,
        "kept_particle_regions_min_median_max": [kept_parts[0], kept_parts[len(kept_parts) // 2], kept_parts[-1]],
        "kept_pixels_ge_40_min_median_max": [kept_bright[0], kept_bright[len(kept_bright) // 2], kept_bright[-1]],
        "kept_largest_region_min_median_max": [kept_blob[0], kept_blob[len(kept_blob) // 2], kept_blob[-1]],
        "closest_pair_mad": round(min_pair[0], 4), "closest_pair": [min_pair[1], min_pair[2]],
        "clips_with_kept_frames": clips_kept, "samples": len(rows), "total_bytes": total_bytes,
        "samples_per_campaign": dict(sorted(per_campaign.items())),
        "rule": "on the 1600x479 crop: pass if (a) >= %d pixels >= %d, (b) largest 4-connected region >= %d has <= %d pixels, (c) >= %d 4-connected regions >= %d with >= %d pixels; at most %d per clip (first and last passing)" % (MIN_BRIGHT, LEVEL, GLARE_LEVEL, MAX_BLOB, MIN_PARTICLES, LEVEL, PARTICLE_MIN_PX, MAX_PER_CLIP),
    }
    with open(os.path.join(fdir, "build_summary.json"), "w", encoding="utf-8") as o:
        json.dump(summary, o, indent=1, sort_keys=True)
    print(json.dumps(summary, sort_keys=True))
    if len(rows) < 50:
        raise SystemExit("FATAL: only %d frames kept" % len(rows))


if __name__ == "__main__":
    main()
