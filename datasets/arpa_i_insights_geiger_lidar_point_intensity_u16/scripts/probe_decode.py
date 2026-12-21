#!/usr/bin/env python3
"""Author-time decode probe for the selected COPC tiles (range requests only).

For each tile in a selection TSV, curl byte-range GETs fetch:
  * the LAS header and VLRs;
  * the chunk table and EVLRs at the end of the file;
  * five LASzip chunks: the first two, the middle one and the last two.
The ranges are written at their true offsets into a sparse local file of the
tile's full size, so tools/laz/laszip.py sees a normal file. The probe then:
  * checks the header: LAS 1.4, PDRF 7, 36-byte records;
  * checks that the chunk table point total equals the header count;
  * decodes the five chunks with decode_layered_chunk;
  * checks the empirical intensity lattice (scripts/lattice.py) on the decoded
    points;
  * checks that every non-XYZ, non-intensity byte (offsets 14..35) is constant.
A tile that fails is reported FAIL and must be excluded (select_tiles.py
--exclude), never skipped silently. Output: the selection columns plus
point_count (becomes sources.tsv), and a probe report.
Usage: probe_decode.py SELECTED_TSV WORK_DIR LAZ_DIR SOURCES_OUT PROBE_OUT [--jobs N]
"""
import argparse
import multiprocessing
import os
import struct
import subprocess
import sys

LAZ_DIR = None
HERE = os.path.dirname(os.path.abspath(__file__))
PAD = bytes(16)


def fetch_range(url, start, end_incl):
    out = subprocess.run(
        ["curl", "-fsS", "--max-time", "120", "--retry", "5", "-r", f"{start}-{end_incl}", url],
        check=True, capture_output=True).stdout
    if len(out) != end_incl - start + 1:
        raise RuntimeError(f"range {start}-{end_incl} returned {len(out)} bytes")
    return out


def probe(job):
    tile, size, url, work, laz_dir = job
    sys.path.insert(0, laz_dir)
    sys.path.insert(0, HERE)
    import laszip
    from lattice import check_lattice

    path = os.path.join(work, tile.replace("/", "__"))
    try:
        with open(path, "wb") as fh:
            fh.truncate(size)
        head = fetch_range(url, 0, 65535)
        offset_points = struct.unpack_from("<I", head, 96)[0]
        if offset_points + 8 > len(head):
            head = fetch_range(url, 0, offset_points + 7)
        (table_off,) = struct.unpack_from("<q", head, offset_points)
        tail = fetch_range(url, table_off, size - 1)
        with open(path, "r+b") as fh:
            fh.write(head)
            fh.seek(table_off)
            fh.write(tail)
        hdr = laszip.read_header(path)
        if (hdr["version"], hdr["point_format"], hdr["point_record_length"]) != ("1.4", 7, 36):
            raise RuntimeError(f"layout {hdr['version']} pf{hdr['point_format']} rl{hdr['point_record_length']}")
        with open(path, "rb") as fh:
            _compressor, items, table = laszip._chunk_plan(fh, hdr)
        entries = table["entries"]
        if not entries:
            raise RuntimeError("no chunk table")
        if sum(c for c, _ in entries) != hdr["point_count"]:
            raise RuntimeError("chunk table point total != header point count")
        starts = [table["chunks_start"]]
        for _c, nb in entries:
            starts.append(starts[-1] + nb)
        if starts[-1] != table_off:
            raise RuntimeError("chunks do not end at the chunk table")
        m = len(entries)
        picks = sorted({0, min(1, m - 1), m // 2, max(m - 2, 0), m - 1})
        hist = {}
        decoded = 0
        const = {}
        for ci in picks:
            count, nbytes = entries[ci]
            buf = fetch_range(url, starts[ci], starts[ci] + nbytes - 1)
            recs, _end, stored = laszip.decode_layered_chunk(buf + PAD, items, 36, None)
            if stored != count:
                raise RuntimeError(f"chunk {ci} stores {stored} != table {count}")
            recs = bytes(recs[: count * 36])
            part = bytearray(2 * count)
            part[0::2] = recs[12::36]
            part[1::2] = recs[13::36]
            for (v,) in struct.iter_unpack("<H", part):
                hist[v] = hist.get(v, 0) + 1
            for off in range(14, 36):
                const.setdefault(off, set()).update(set(recs[off::36]))
            decoded += count
        varying = [off for off, s in const.items() if len(s) > 1]
        if varying:
            raise RuntimeError(f"non-constant auxiliary bytes at offsets {varying}")
        ok, msg, sites, pairs, top_level = check_lattice(hist)
        if not ok:
            raise RuntimeError(f"lattice: {msg}")
        return (tile, "OK", hdr["point_count"], m, len(picks), decoded, len(hist), sites, pairs,
                min(hist), max(hist), top_level, max(hist.values()) / decoded,
                f"byte14={sorted(const[14])[0]} class={sorted(const[16])[0]}", "")
    except Exception as exc:  # noqa: BLE001 - reported, never skipped
        return (tile, "FAIL", 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0.0, "", f"{type(exc).__name__}: {exc}")
    finally:
        if os.path.exists(path):
            os.remove(path)


def main():
    global LAZ_DIR
    ap = argparse.ArgumentParser()
    ap.add_argument("selected")
    ap.add_argument("work")
    ap.add_argument("laz_dir")
    ap.add_argument("sources_out")
    ap.add_argument("probe_out")
    ap.add_argument("--jobs", type=int, default=8)
    a = ap.parse_args()
    LAZ_DIR = os.path.abspath(a.laz_dir)
    os.makedirs(a.work, exist_ok=True)
    lines = open(a.selected, encoding="utf-8").read().splitlines()
    jobs = []
    for line in lines[1:]:
        f = line.split("\t")
        jobs.append((f[1], int(f[2]), f[5], a.work, LAZ_DIR))
    with multiprocessing.Pool(a.jobs) as pool:
        results = pool.map(probe, jobs)
    with open(a.probe_out, "w", encoding="utf-8") as fh:
        fh.write("tile\tstatus\tpoint_count\tchunks\tchunks_probed\tpoints_probed\tdistinct\t"
                 "lattice_sites\tpair_sites\tmin\tmax\ttop_level\ttop_share\tconstants\terror\n")
        for r in results:
            row = "\t".join(str(x) if str(x) != "" else "-" for x in r)
            fh.write(row + "\n")
            print(row)
    fails = [r[0] for r in results if r[1] != "OK"]
    print(f"probed={len(results)} failed={len(fails)} {fails}")
    if not fails:
        with open(a.sources_out, "w", encoding="utf-8") as fh:
            fh.write(lines[0] + "\tpoint_count\n")
            for line, r in zip(lines[1:], results):
                fh.write(f"{line}\t{r[2]}\n")
    else:
        raise SystemExit("probe failures: exclude them and re-run selection")


if __name__ == "__main__":
    main()
