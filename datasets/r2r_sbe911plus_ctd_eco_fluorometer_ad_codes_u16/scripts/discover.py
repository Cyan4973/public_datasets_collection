#!/usr/bin/env python3
"""Resolve the pinned R2R CTD bag selection (used by discover.sh only).

list        SBE 911plus raw filesets (format 100073) from ctd_filesets.json
            -> cruise, fileset, vessel, service_url
globus      read redirects.tsv, print resolved Globus tarball URLs
permissive  read heads/<base>.gz (64 KB range GETs) and keep bags whose
            bag-info.txt passes the license/model/format/raw/identity checks
            and whose first .XMLCON member ends within the first
            FIRST_XMLCON_LIMIT bytes of the uncompressed tar stream
            (estimated from file-info.txt order) -> perm.tsv
grab        stdin = streamed bag; save the first .XMLCON member and the first
            .hex header to xml/<base>.*, stopping early
eco         perm.tsv rows whose first .XMLCON is an unsuppressed SBE 911plus
            configuration with a WET Labs ECO-AFL/FL voltage sensor
select      apply the size window and per-vessel spread -> sources.tsv
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tarfile
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import r2r_bag  # noqa: E402
import sbe911_config  # noqa: E402

FIRST_XMLCON_LIMIT = 5_000_000
MIN_TAR_BYTES = 10_000_000
MAX_TAR_BYTES = 150_000_000
PER_VESSEL = 2


def cmd_list(disc: Path) -> None:
    rows = json.loads((disc / "ctd_filesets.json").read_text())["data"]
    keep = [r for r in rows if r.get("make_model_name") in ("SeaBird SBE-911+", "SeaBird SBE-911+ [data]")
            and r.get("format_id") == 100073 and r.get("proclevel") == "raw"]
    for r in sorted(keep, key=lambda r: (r["cruise_id"], r["fileset_id"])):
        vessel = r["vessel_name"].replace(" ", "_")
        print(f"{r['cruise_id']}\t{r['fileset_id']}\t{vessel}\t{r['download_url']}")


def cmd_globus(disc: Path) -> None:
    for line in (disc / "redirects.tsv").read_text().splitlines():
        parts = line.split("\t")
        if len(parts) >= 3 and parts[1] == "303" and ".data.globus.org/" in parts[2]:
            print(parts[2])


def first_xmlcon_end(tags: dict[str, bytes]) -> int | None:
    off = sum(512 + ((len(v) + 511) // 512) * 512 for v in tags.values())
    for line in tags["file-info.txt"].decode("utf-8", "replace").splitlines():
        parts = line.split("\t")
        if len(parts) != 4:
            continue
        path, size = parts[2], int(parts[3])
        hdr = 512 if len(path) < 80 else 1536  # GNU long-name entry
        if path.lower().endswith(".xmlcon"):
            return off + hdr + size
        off += hdr + ((size + 511) // 512) * 512
    return None


def cmd_permissive(disc: Path) -> None:
    cands = {}
    for line in (disc / "candidates.tsv").read_text().splitlines():
        cruise, fileset, vessel, url = line.split("\t")
        cands[f"{cruise}_{fileset}_ctd"] = (cruise, fileset, vessel, url)
    stats = defaultdict(int)
    with (disc / "perm.tsv").open("w") as out:
        for gurl in (disc / "globus.txt").read_text().split():
            base = gurl.rsplit("/", 1)[1][: -len(".tar.gz")]
            if base not in cands:
                stats["not_candidate"] += 1
                continue
            cruise, fileset, vessel, url = cands[base]
            head = disc / "heads" / f"{base}.gz"
            if not head.exists() or head.stat().st_size == 0:
                stats["no_head"] += 1
                continue
            try:
                tags = r2r_bag.prefix_tag_files(head.read_bytes())
            except Exception:
                stats["head_unreadable"] += 1
                continue
            if not all(t in tags for t in r2r_bag.TAG_FILES):
                stats["tags_incomplete"] += 1
                continue
            info = r2r_bag.parse_bag_info(tags["bag-info.txt"].decode("utf-8", "replace"))
            problems = r2r_bag.check_bag_info(info, cruise, fileset)
            if problems:
                stats["license" if problems[0].startswith("license") else "bag_info_other"] += 1
                continue
            end = first_xmlcon_end(tags)
            if end is None:
                stats["no_xmlcon"] += 1
                continue
            if end > FIRST_XMLCON_LIMIT:
                stats["first_xmlcon_beyond_limit"] += 1
                continue
            stats["permissive_probe"] += 1
            out.write(f"{base}\t{cruise}\t{fileset}\t{vessel}\t{url}\t{gurl}\t{info['R2R-License']}\t{end}\n")
    print(dict(stats), file=sys.stderr)


def cmd_grab(disc: Path, base: str) -> None:
    got_x = got_h = False
    seen = 0
    with tarfile.open(fileobj=sys.stdin.buffer, mode="r|gz") as tf:
        for ti in tf:
            seen = ti.offset_data + ti.size
            name = ti.name.lower()
            if name.endswith(".xmlcon") and not got_x:
                (disc / "xml" / f"{base}.xmlcon").write_bytes(tf.extractfile(ti).read())
                got_x = True
            elif name.endswith(".hex") and not got_h:
                hdr = tf.extractfile(ti).read(30000).split(b"*END*")[0]
                (disc / "xml" / f"{base}.hexhdr").write_bytes(hdr)
                got_h = True
            if got_x and got_h or seen > 4 * FIRST_XMLCON_LIMIT:
                break


def cmd_eco(disc: Path) -> None:
    for line in (disc / "perm.tsv").read_text().splitlines():
        base = line.split("\t")[0]
        x = disc / "xml" / f"{base}.xmlcon"
        if not x.exists():
            continue
        try:
            sbe911_config.parse_xmlcon(x.read_bytes())
        except Exception:
            continue
        print(base)


def cmd_select(disc: Path, sources_out: Path) -> None:
    perm = {l.split("\t")[0]: l.split("\t") for l in (disc / "perm.tsv").read_text().splitlines()}
    sizes = {}
    for line in (disc / "bag_sizes.tsv").read_text().splitlines():
        base, length = line.split("\t")
        if length.isdigit():
            sizes[base] = int(length)
    by_vessel = defaultdict(list)
    for base in (disc / "eco.txt").read_text().split():
        size = sizes.get(base, 0)
        if MIN_TAR_BYTES <= size <= MAX_TAR_BYTES:
            by_vessel[perm[base][3]].append(base)
    selected = []
    for vessel in sorted(by_vessel):
        bags = sorted(by_vessel[vessel])
        n = len(bags)
        if n <= PER_VESSEL:
            idx = list(range(n))
        else:
            idx = sorted({round(i * (n - 1) / (PER_VESSEL - 1)) for i in range(PER_VESSEL)})
        selected += [bags[i] for i in idx]
    selected.sort()
    with sources_out.open("w") as fh:
        fh.write("cruise_id\tfileset_id\tvessel\tservice_url\tresolved_url\ttar_bytes\tpayload_oxum\t"
                 "tagmanifest_md5\tlicense\n")
        for base in selected:
            p = perm[base]
            tags = r2r_bag.prefix_tag_files((disc / "heads" / f"{base}.gz").read_bytes())
            info = r2r_bag.parse_bag_info(tags["bag-info.txt"].decode("utf-8"))
            tmd5 = hashlib.md5(tags["tagmanifest-md5.txt"]).hexdigest()
            fh.write(f"{p[1]}\t{p[2]}\t{p[3]}\t{p[4]}\t{p[5]}\t{sizes[base]}\t{info['Payload-Oxum']}\t"
                     f"{tmd5}\t{p[6]}\n")
    eligible = sum(len(v) for v in by_vessel.values())
    print(f"eco_bags={len((disc / 'eco.txt').read_text().split())} in_size_window={eligible} "
          f"vessels={len(by_vessel)} selected={len(selected)} "
          f"tar_bytes={sum(sizes[b] for b in selected)}", file=sys.stderr)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["list", "globus", "permissive", "grab", "eco", "select"])
    ap.add_argument("--disc-dir", type=Path, required=True)
    ap.add_argument("--base")
    ap.add_argument("--sources-out", type=Path)
    a = ap.parse_args()
    if a.command == "list":
        cmd_list(a.disc_dir)
    elif a.command == "globus":
        cmd_globus(a.disc_dir)
    elif a.command == "permissive":
        cmd_permissive(a.disc_dir)
    elif a.command == "grab":
        cmd_grab(a.disc_dir, a.base)
    elif a.command == "eco":
        cmd_eco(a.disc_dir)
    else:
        cmd_select(a.disc_dir, a.sources_out)


if __name__ == "__main__":
    main()
