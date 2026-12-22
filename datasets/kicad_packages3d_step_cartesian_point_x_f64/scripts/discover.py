#!/usr/bin/env python3
"""Resolve the pinned file list for kicad_packages3d_step_cartesian_point_x_f64.

Run once by the recipe author (via ../discover.sh); its output
scripts/eligible_step_files.tsv is committed with the recipe, so download.sh
never needs to re-screen. Network I/O goes through curl (subprocess) only.

Steps (all anonymous, metadata-sized requests against tag 10.0.9):
1. GitLab REST tree API, recursive, keyset pagination -> every *.step path and
   its git blob oid (SHA-1 of "blob <size>\\0" + content).
2. GitLab GraphQL repository.blobs(ref, paths) in batches of 80 -> blob sizes.
3. Size pre-screen: files under MIN_SIZE bytes are skipped. KiCad/OCCT models
   need >= ~200 bytes of file per CARTESIAN_POINT, so a < 100,000-byte file
   cannot reach the build's 1,000-point floor.
4. Header screen: HTTP range GET of bytes 0-8191 of each remaining file; the
   FILE_NAME header must carry the exact KiCad/OCCT generator triple
   (scripts/step_header.py). Everything else (kicad StepUp/FreeCAD exports,
   vendor files, hand-authored CadQuery exports by other authors) is dropped.
"""
import argparse
import collections
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.parse

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import step_header  # noqa: E402

PROJECT = "21604637"
FULL_PATH = "kicad/libraries/kicad-packages3D"
REF = "10.0.9"
RAW = f"https://gitlab.com/{FULL_PATH}/-/raw/{REF}/"
MIN_SIZE = 100_000
HEAD_BYTES = 8192


def curl(args, retries=6):
    for attempt in range(retries):
        p = subprocess.run(["curl", "-sS", "-f", "--retry", "5", "--retry-delay", "5",
                            "--max-time", "120"] + args, capture_output=True)
        if p.returncode == 0:
            return p.stdout
        time.sleep(10 * (attempt + 1))
    raise RuntimeError(f"curl failed: {args[-1]} {p.stderr.decode(errors='replace')}")


def list_tree():
    url = (f"https://gitlab.com/api/v4/projects/{PROJECT}/repository/tree"
           f"?ref={REF}&recursive=true&per_page=100&pagination=keyset")
    out = []
    hdr = os.path.join(tempfile.mkdtemp(), "headers.txt")
    while url:
        body = curl(["-D", hdr, url])
        out.extend(json.loads(body))
        url = None
        # The header dump may hold a proxy CONNECT block first; scan all lines.
        for line in open(hdr, encoding="latin-1").read().splitlines():
            if line.lower().startswith("link:"):
                for part in line.split(":", 1)[1].split(","):
                    if 'rel="next"' in part:
                        url = part.split(";")[0].strip()[1:-1]
        time.sleep(0.3)
    return out


def blob_sizes(paths):
    sizes = {}
    for i in range(0, len(paths), 80):
        chunk = paths[i:i + 80]
        q = ('{ project(fullPath:"%s") { repository { blobs(ref:"%s", paths:%s) '
             '{ nodes { path size oid } } } } }' % (FULL_PATH, REF, json.dumps(chunk)))
        body = curl(["-X", "POST", "https://gitlab.com/api/graphql", "-H",
                     "Content-Type: application/json", "--data-binary", json.dumps({"query": q})])
        for n in json.loads(body)["data"]["project"]["repository"]["blobs"]["nodes"]:
            sizes[n["path"]] = (int(n["size"]), n["oid"])
        time.sleep(0.3)
    return sizes


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out-dir", required=True)
    a = ap.parse_args()
    os.makedirs(a.out_dir, exist_ok=True)
    tree = [e for e in list_tree() if e["type"] == "blob" and e["path"].lower().endswith(".step")]
    tree.sort(key=lambda e: e["path"])
    print(f"tree_step_files={len(tree)}", flush=True)
    sizes = blob_sizes([e["path"] for e in tree])
    inv = open(os.path.join(a.out_dir, "step_inventory.tsv"), "w")
    inv.write("path\tblob_oid\tsize_bytes\tscreen\tauthor\torganization\tpreprocessor_version\toriginating_system\ttime_stamp\n")
    eligible = []
    counts = collections.Counter()
    for k, e in enumerate(tree):
        size, oid = sizes[e["path"]]
        if oid != e["id"]:
            raise SystemExit(f"oid mismatch tree vs graphql: {e['path']}")
        f = None
        if size < MIN_SIZE:
            screen = "skip_small"
        else:
            head = curl(["-r", f"0-{HEAD_BYTES - 1}", RAW + urllib.parse.quote(e["path"])])
            f = step_header.parse_file_name(head.decode("latin-1"))
            screen = "kicad_occt" if step_header.is_kicad_occt(f) else ("no_header" if f is None else "other_generator")
            time.sleep(0.15)
        counts[screen] += 1
        g = f or {}
        inv.write("\t".join([e["path"], oid, str(size), screen] +
                            [g.get(x, "").replace("\t", " ").replace("\r", " ").replace("\n", " ")
                             for x in ("author", "organization", "preprocessor_version",
                                       "originating_system", "time_stamp")]) + "\n")
        if screen == "kicad_occt":
            eligible.append((e["path"], oid, size))
        if k % 250 == 0:
            print(f"[{k}/{len(tree)}] {dict(counts)}", flush=True)
            inv.flush()
    inv.close()
    with open(os.path.join(a.out_dir, "eligible_step_files.tsv"), "w") as fh:
        fh.write("path\tblob_oid\tsize_bytes\n")
        for p, oid, size in eligible:
            fh.write(f"{p}\t{oid}\t{size}\n")
    print(f"screen_counts={dict(counts)} eligible={len(eligible)} "
          f"eligible_bytes={sum(s for _, _, s in eligible)}", flush=True)


if __name__ == "__main__":
    main()
