#!/usr/bin/env python3
"""Resolve the pinned file list (sources.tsv / excluded.tsv) from the Dataverse
version-1.0 JSON plus per-file header probes collected by discover.sh.

Inputs:
  --dataset-json  dataset_version_1.0.json
  --headers DIR   <datafile_id>.bin  = bytes 0..6143 of each named .abf file
  --windows DIR   <datafile_id>.bin  = 4096 data bytes at offset 6144+2*200000
                  (only needed for header-passing files; used to detect files
                   whose data section is a copy of another file)
  --abf-dir DIR   downloaded .abf files (full data sections) of the
                  header-passing candidates; enables the partial-overlap pass
  --refine-existing  apply only the partial-overlap pass to the sources.tsv /
                  excluded.tsv already in --out-dir (needs --abf-dir)
Outputs: sources.tsv and excluded.tsv in --out-dir.

Partial-overlap pass: for every candidate data section, and for its int16
first differences (wrapped to int16), every even byte offset i whose byte is
0x5a with i+64 <= len gives a 64-byte key (32 int16 values); keys whose 32
values are all equal are skipped. Two files sharing any key overlap; the
shorter file of each overlapping pair is excluded, with the number of its
values that equal the partner at the dominant alignment.
"""
import argparse
import array
import collections
import hashlib
import importlib.util
import json
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("abf1", os.path.join(HERE, "abf1.py"))
abf1 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(abf1)

AUTO_NAME = re.compile(r"^\d{4}_\d{2}_\d{2}_\d{4}\.abf$")
CELL_PREFIX = re.compile(r"^\d{5,6}-")  # mmddyy-[cell-]condition
TARGET_SCALE = "0.0305176"  # pA per code: 10 V / 32768 / (0.5 mV/pA * telegraph gain 20)

SOURCE_COLS = ["filename", "datafile_id", "size_bytes", "md5", "paper_category",
               "acq_length", "data_ptr_blocks", "channel_name", "telegraph_gain",
               "pa_per_code"]


ANCHOR = b"\x5a"
KEY_BYTES = 64


def anchor_keys(data):
    """{8-byte blake2b digest of key: value offset} for the anchor rule."""
    out = {}
    n = len(data)
    i = data.find(ANCHOR)
    while i != -1 and i + KEY_BYTES <= n:
        if not i & 1:
            k = data[i:i + KEY_BYTES]
            if k != k[:2] * (KEY_BYTES // 2):
                out.setdefault(hashlib.blake2b(k, digest_size=8).digest(), i // 2)
        i = data.find(ANCHOR, i + 1)
    return out


def int16_deltas(raw):
    a = array.array("h")
    a.frombytes(raw)
    return array.array("h", [((y - x + 32768) & 0xFFFF) - 32768
                             for x, y in zip(a, a[1:])]).tobytes()


def read_section(abf_dir, r):
    with open(os.path.join(abf_dir, r["filename"]), "rb") as fh:
        h = abf1.parse_header(fh.read(abf1.HEADER_BYTES))
    if h["actual_acq_length"] != int(r["acq_length"]):
        raise SystemExit("%s: acq length disagrees with the probe" % r["filename"])
    return abf1.read_codes(os.path.join(abf_dir, r["filename"]), h)


def overlap_exclusions(recs, abf_dir):
    """Return [(rec, reason)] dropping the shorter file of each overlapping pair."""
    shifts = collections.Counter()  # (i, j, shift) with value j[k + shift] == i[k]
    for domain in ("raw", "delta"):
        owner = {}
        for j, r in enumerate(recs):
            raw = read_section(abf_dir, r)
            data = raw if domain == "raw" else int16_deltas(raw)
            for k, off in anchor_keys(data).items():
                o = owner.get(k)
                if o is None:
                    owner[k] = (j, off)
                elif o[0] != j:
                    shifts[(o[0], j, off - o[1])] += 1
    best = {}
    for (i, j, s), c in shifts.items():
        if c > best.get((i, j), (0, 0))[1]:
            best[(i, j)] = (s, c)
    dropped = {}
    for (i, j), (s, _c) in sorted(best.items()):
        a, b = recs[i], recs[j]
        if a["filename"] in dropped or b["filename"] in dropped:
            continue
        # drop the shorter; ties drop the longer filename
        la, lb = int(a["acq_length"]), int(b["acq_length"])
        if (la, -len(a["filename"])) < (lb, -len(b["filename"])):
            short, keep, shift = a, b, s
        else:
            short, keep, shift = b, a, -s
        A = array.array("h")
        A.frombytes(read_section(abf_dir, short))
        B = array.array("h")
        B.frombytes(read_section(abf_dir, keep))
        lo, hi = max(0, -shift), min(len(A), len(B) - shift)
        equal = sum(1 for k in range(lo, hi) if A[k] == B[k + shift])
        dropped[short["filename"]] = (short, "data section overlaps %s (%d of %d values)"
                                      % (keep["filename"], equal, len(A)))
    return list(dropped.values())


def write_tsvs(out_dir, final, excluded):
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "sources.tsv"), "w") as out:
        out.write("\t".join(SOURCE_COLS) + "\n")
        for r in final:
            out.write("\t".join(str(r[c]) for c in SOURCE_COLS) + "\n")
    with open(os.path.join(out_dir, "excluded.tsv"), "w") as out:
        out.write("filename\tdatafile_id\tsize_bytes\treason\n")
        for r, why in sorted(excluded, key=lambda x: x[0]["filename"]):
            out.write("%s\t%s\t%s\t%s\n" % (r["filename"], r["datafile_id"], r["size_bytes"], why))
    print("kept=%d bytes=%d values=%d excluded=%d" % (
        len(final), sum(int(r["size_bytes"]) for r in final),
        sum(int(r["acq_length"]) for r in final), len(excluded)))


def refine_existing(out_dir, abf_dir):
    import csv
    with open(os.path.join(out_dir, "sources.tsv"), newline="") as fh:
        final = list(csv.DictReader(fh, delimiter="\t"))
    with open(os.path.join(out_dir, "excluded.tsv"), newline="") as fh:
        excluded = [(r, r.pop("reason")) for r in csv.DictReader(fh, delimiter="\t")]
    drops = overlap_exclusions(final, abf_dir)
    names = {r["filename"] for r, _ in drops}
    for r, why in drops:
        print("overlap: drop %s: %s" % (r["filename"], why))
    write_tsvs(out_dir, [r for r in final if r["filename"] not in names], excluded + drops)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset-json", required=True)
    ap.add_argument("--headers", required=True)
    ap.add_argument("--windows")
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--list-window-ids", action="store_true",
                    help="print datafile ids that need a data-window probe and exit")
    ap.add_argument("--abf-dir")
    ap.add_argument("--refine-existing", action="store_true")
    a = ap.parse_args()

    if a.refine_existing:
        if not a.abf_dir:
            raise SystemExit("--refine-existing needs --abf-dir")
        refine_existing(a.out_dir, a.abf_dir)
        return

    files = json.load(open(a.dataset_json))["data"]["files"]
    kept, excluded = [], []
    for f in sorted(files, key=lambda x: x["dataFile"]["filename"]):
        d = f["dataFile"]
        name = d["filename"]
        if not name.lower().endswith(".abf") or AUTO_NAME.match(name):
            continue
        cats = [c for c in f.get("categories", []) if c != "Data"]
        rec = {"filename": name, "datafile_id": d["id"], "size_bytes": d["filesize"],
               "md5": d["md5"], "paper_category": cats[0] if cats else ""}
        hp = os.path.join(a.headers, "%d.bin" % d["id"])
        with open(hp, "rb") as fh:
            hb = fh.read()
        try:
            h = abf1.parse_header(hb)
        except ValueError as e:
            excluded.append((rec, "header: %s" % e))
            continue
        bad = abf1.selection_failures(h, d["filesize"])
        if bad:
            excluded.append((rec, "header: " + "; ".join(bad)))
            continue
        rec.update({"acq_length": h["actual_acq_length"],
                    "data_ptr_blocks": h["data_section_ptr"],
                    "channel_name": h["channel_name"],
                    "telegraph_gain": "%g" % h["telegraph_addit_gain"],
                    "pa_per_code": abf1.scale_key(h)})
        if rec["pa_per_code"] != TARGET_SCALE:
            excluded.append((rec, "gain regime %s pA/code (telegraph gain %s), not the dominant %s"
                             % (rec["pa_per_code"], rec["telegraph_gain"], TARGET_SCALE)))
            continue
        low = name.lower()
        if "oncell" in low or "on cell" in low:
            excluded.append((rec, "cell-attached (on-cell) recording"))
            continue
        if "filtered" in low:
            excluded.append((rec, "post-processed (filtered/cropped) re-save of another recording"))
            continue
        if not CELL_PREFIX.match(name):
            excluded.append((rec, "no <date>- recording identifier (unlabelled file)"))
            continue
        kept.append(rec)

    if a.list_window_ids:
        for r in kept:
            print(r["datafile_id"])
        return

    # Data-section copies: identical 4096-byte window at the same offset.
    groups = collections.defaultdict(list)
    for r in kept:
        with open(os.path.join(a.windows, "%d.bin" % r["datafile_id"]), "rb") as fh:
            w = fh.read()
        if len(w) != 4096:
            raise SystemExit("bad window probe for %s" % r["filename"])
        groups[(r["acq_length"], hashlib.sha256(w).hexdigest())].append(r)
    final = []
    for r in kept:
        g = groups[(r["acq_length"], hashlib.sha256(
            open(os.path.join(a.windows, "%d.bin" % r["datafile_id"]), "rb").read()).hexdigest())]
        keep = sorted(g, key=lambda x: (len(x["filename"]), x["filename"]))[0]
        if keep is r:
            final.append(r)
        else:
            excluded.append((r, "data section copies %s" % keep["filename"]))

    if a.abf_dir:
        drops = overlap_exclusions(final, a.abf_dir)
        names = {r["filename"] for r, _ in drops}
        final = [r for r in final if r["filename"] not in names]
        excluded.extend(drops)
    write_tsvs(a.out_dir, final, excluded)
    print("excluded reasons:", collections.Counter(w.split(":")[0].split(" (")[0][:40]
                                                   for _, w in excluded))


if __name__ == "__main__":
    main()
