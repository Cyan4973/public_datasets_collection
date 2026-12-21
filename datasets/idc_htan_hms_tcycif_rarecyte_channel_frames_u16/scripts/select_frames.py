#!/usr/bin/env python3
"""Authoring-time frame selection (documentation of how frames.tsv was made).

Not called by download.sh/build.sh/verify.sh. It was run once on 2026-12-21
from a scratch directory holding small metadata probes:

  inst.json   IDC v3 /sql result: every htan_hms SM instance whose ImageType
              contains VOLUME and NONE (576 rows), joined with `index`
  hdr/full/<crdc_instance_uuid>.bin/.h   first 32 KiB + HTTP headers of each
              full-resolution instance (ETag, total size)
  lowdna.json + lowpix/<PatientID>.u16   the single 1024x1024 frame of the
              smallest RESAMPLED pyramid level of each slide's DNA (cycle 1,
              OpticalPathIdentifier 0) channel (1/32 or 1/64 scale), used only
              as a tissue map; it is never emitted.

Rule (deterministic):
  1. Grid of complete full-resolution 1024x1024 tiles: rows
     0..floor(TotalPixelMatrixRows/1024)-1, cols 0..floor(Cols/1024)-1 (the
     last partial row/column, which DICOM pads, is never eligible).
  2. For each complete tile, the footprint on the overview (scale factor
     f = full cols / overview cols) gives a DNA mean and a 10th percentile.
     Slide background bg = 10th percentile of the whole overview matrix.
  3. A tile is "interior tissue" when its footprint p10 >= 4*bg (no empty glass
     anywhere in the tile) and the footprint mean of all 8 neighbouring tiles
     is >= 4*bg (away from tissue borders and the slide edge).
  4. Sort interior tiles by TILED_FULL frame index k = row*tile_cols + col and
     take ranks floor((i + 0.5) * N / 4), i = 0..3: four positions per slide,
     spread over the tissue.
  5. DNA series: the DNA (cycle 1, path 0) frame at all four positions.
     Marker series: markers M = [Pan-cytokeratin, Aortic smooth muscle actin,
     CD45, CD68, Antigen Ki67, CD31] (first-cycle instances); marker j of slide
     number s (0..15 in PatientID order) is taken at position (j + s) % 4, so
     every marker is sampled on every slide and positions rotate.
"""
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dicom_sm as D  # noqa: E402

DNA = "DNA"
MARKERS = ["Pan-cytokeratin", "Aortic smooth muscle actin", "CD45", "CD68", "Antigen Ki67", "CD31"]
POSITIONS = 4
FACTOR = 4.0


def slug(name):
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


def main(work):
    work = Path(work)
    inst = json.loads((work / "inst.json").read_text())["rows"]
    low = {x["patient"]: x for x in json.loads((work / "lowdna.json").read_text())}
    by_slide = {}
    for r in inst:
        f = work / "hdr" / "full" / r["crdc_instance_uuid"]
        h = D.parse_header(f.with_suffix(".bin").read_bytes())
        geo = D.check_sm_header(h)
        hh = f.with_suffix(".h").read_text()
        etag = re.search(r'ETag: "([0-9a-f]{32})"', hh).group(1)
        size = int(re.search(r"Content-Range: bytes 0-\d+/(\d+)", hh).group(1))
        if size != r["instance_size"]:
            raise SystemExit("size mismatch %s" % r["crdc_instance_uuid"])
        op = h["optical_paths"][0]
        by_slide.setdefault(r["PatientID"], {})[op["OpticalPathDescription"]] = dict(
            patient=r["PatientID"], series_uuid=r["crdc_series_uuid"], inst=r["crdc_instance_uuid"],
            sop=h["SOPInstanceUID"], opid=op["OpticalPathIdentifier"], marker=op["OpticalPathDescription"],
            size=size, etag=etag, off=h["pixel_offset"], nf=geo["frames"], cols=geo["cols"], rows=geo["rows"],
            tc=geo["tile_cols"])
    rows_out = []
    for s, p in enumerate(sorted(by_slide)):
        ch = by_slide[p]
        dna = ch[DNA]
        lw = low[p]
        lc, lr = D.scalar(lw["tc"]), D.scalar(lw["tr"])
        import array
        a = array.array("H")
        a.frombytes((work / "lowpix" / ("%s.u16" % p)).read_bytes())
        allv = sorted(a[y * 1024 + x] for y in range(lr) for x in range(lc))
        bg = allv[len(allv) // 10]
        f = dna["cols"] / lc
        gr, gc = dna["rows"] // 1024, dna["cols"] // 1024
        stats = {}
        for ti in range(gr):
            for tj in range(gc):
                x0, x1 = int(tj * 1024 / f), int((tj + 1) * 1024 / f)
                y0, y1 = int(ti * 1024 / f), int((ti + 1) * 1024 / f)
                v = sorted(a[y * 1024 + x] for y in range(y0, y1) for x in range(x0, x1))
                stats[(ti, tj)] = (sum(v) / len(v), v[len(v) // 10])
        interior = []
        for (ti, tj), (mean, p10) in stats.items():
            if p10 < FACTOR * bg:
                continue
            ok = True
            for di in (-1, 0, 1):
                for dj in (-1, 0, 1):
                    nb = stats.get((ti + di, tj + dj))
                    if nb is None or nb[0] < FACTOR * bg:
                        ok = False
            if ok:
                interior.append(ti * dna["tc"] + tj)
        interior.sort()
        n = len(interior)
        if n < POSITIONS:
            raise SystemExit("%s: only %d interior tiles" % (p, n))
        pos = [interior[int((i + 0.5) * n / POSITIONS)] for i in range(POSITIONS)]
        print("%s bg=%d f=%.1f interior=%d positions=%s" % (p, bg, f, n, pos), file=sys.stderr)
        picks = [("tcycif_dna_hoechst_frame_u16", DNA, k) for k in pos]
        for j, m in enumerate(MARKERS):
            picks.append(("tcycif_antibody_marker_frame_u16", m, pos[(j + s) % POSITIONS]))
        for series_id, m, k in picks:
            c = ch[m]
            if c["off"] + (k + 1) * 2097152 > c["size"] or c["tc"] != dna["tc"] or c["nf"] != dna["nf"]:
                raise SystemExit("lattice mismatch %s %s" % (p, m))
            start = c["off"] + k * 2097152
            rows_out.append([series_id, p, c["series_uuid"], c["inst"], c["sop"], c["opid"], c["marker"], slug(c["marker"]),
                             c["size"], c["etag"], c["off"], c["nf"], c["cols"], c["rows"], k // c["tc"], k % c["tc"], k,
                             start, start + 2097152 - 1])
    cols = ["series_id", "patient_id", "crdc_series_uuid", "crdc_instance_uuid", "sop_instance_uid", "optical_path_id",
            "marker", "marker_slug", "object_size", "s3_etag", "pixel_offset", "number_of_frames", "matrix_cols",
            "matrix_rows", "tile_row", "tile_col", "frame_index", "byte_start", "byte_end"]
    print("\t".join(cols))
    for r in rows_out:
        print("\t".join(str(x) for x in r))


if __name__ == "__main__":
    main(sys.argv[1])
