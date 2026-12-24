#!/usr/bin/env python3
"""Resolve the pinned R2R CTD bag selection (used by discover.sh only).

list        raw SBE 911plus filesets (format 100073, bagged) from
            ctd_filesets.json, excluding every fileset pinned by the accepted
            r2r_sbe911plus_ctd_eco_fluorometer_ad_codes_u16 recipe, with
            payload total_bytes in 40-800 MB -> candidates.tsv
globus      read redirects.tsv, print resolved Globus tarball URLs
permissive  read heads/<base>.gz (64 KB range GETs) and keep bags whose
            bag-info.txt passes the license/model/format/raw/identity checks;
            record the uncompressed tar offsets at which the first .XMLCON and
            the first .hex member end (from file-info.txt order) -> perm.tsv
grab        stdin = streamed bag; save the first .XMLCON member and the first
            .hex member to probe/<base>.*, stopping early
check       perm.tsv rows whose first .XMLCON is an unsuppressed-frequency,
            non-averaged SBE 911plus configuration with an SBE 3 temperature
            sensor on a frequency channel, and whose first .hex decodes that
            word into the SBE 3 range -> check.tsv
select      apply the size window and the per-vessel spread -> sources.tsv
"""
from __future__ import annotations

import argparse
import hashlib
import json
import statistics
import sys
import tarfile
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import r2r_bag  # noqa: E402
import sbe911_config  # noqa: E402

PREFIX_LIMIT = 30_000_000       # uncompressed tar bytes streamed per probe
MIN_TAR_BYTES = 8_000_000
MAX_TAR_BYTES = 150_000_000
PER_VESSEL = 2
MIN_NON_TEST_CASTS = 5


def cmd_list(disc: Path, exclude: Path) -> None:
    excluded = {l.split("\t")[1] for l in exclude.read_text().splitlines()[1:] if l.strip()}
    rows = json.loads((disc / "ctd_filesets.json").read_text())["data"]
    keep = [r for r in rows if r.get("make_model_name") in ("SeaBird SBE-911+", "SeaBird SBE-911+ [data]")
            and r.get("format_id") == 100073 and r.get("proclevel") == "raw" and r.get("is_bagged")
            and r.get("download_url") and str(r["fileset_id"]) not in excluded
            and 40e6 <= int(r.get("total_bytes") or 0) <= 800e6]
    for r in sorted(keep, key=lambda r: (r["cruise_id"], r["fileset_id"])):
        vessel = r["vessel_name"].replace(" ", "_")
        print(f"{r['cruise_id']}\t{r['fileset_id']}\t{vessel}\t{r['download_url']}\t"
              f"{r.get('depart_date') or ''}\t{r['total_bytes']}")


def cmd_globus(disc: Path) -> None:
    for line in (disc / "redirects.tsv").read_text().splitlines():
        parts = line.split("\t")
        if len(parts) >= 3 and parts[1] == "303" and ".data.globus.org/" in parts[2]:
            print(parts[2])


def first_member_ends(tags: dict[str, bytes]) -> tuple[int | None, int | None]:
    off = sum(512 + ((len(v) + 511) // 512) * 512 for v in tags.values())
    fx = fh = None
    for line in tags["file-info.txt"].decode("utf-8", "replace").splitlines():
        parts = line.split("\t")
        if len(parts) != 4 or not parts[3].isdigit():
            continue
        path, size = parts[2], int(parts[3])
        hdr = 512 if len(path) < 80 else 1536  # GNU long-name entry
        low = path.lower()
        if fx is None and low.endswith(".xmlcon"):
            fx = off + hdr + size
        if fh is None and low.endswith(".hex"):
            fh = off + hdr + size
        off += hdr + ((size + 511) // 512) * 512
    return fx, fh


def cmd_permissive(disc: Path) -> None:
    cands = {}
    for line in (disc / "candidates.tsv").read_text().splitlines():
        p = line.split("\t")
        cands[f"{p[0]}_{p[1]}_ctd"] = p
    stats = defaultdict(int)
    with (disc / "perm.tsv").open("w") as out:
        for gurl in (disc / "globus.txt").read_text().split():
            base = gurl.rsplit("/", 1)[1][: -len(".tar.gz")]
            if base not in cands:
                stats["not_candidate"] += 1
                continue
            cruise, fileset, vessel, url, depart, _tb = cands[base]
            head = disc / "heads" / f"{base}.gz"
            if not head.exists() or head.stat().st_size == 0 or head.read_bytes()[:2] != b"\x1f\x8b":
                stats["no_gzip_head"] += 1
                continue
            tags = r2r_bag.prefix_tag_files(head.read_bytes())
            if not all(t in tags for t in r2r_bag.TAG_FILES):
                stats["tags_incomplete"] += 1
                continue
            info = r2r_bag.parse_bag_info(tags["bag-info.txt"].decode("utf-8", "replace"))
            problems = r2r_bag.check_bag_info(info, cruise, fileset)
            if problems:
                stats["license" if problems[0].startswith("license") else "bag_info_other"] += 1
                continue
            fx, fh = first_member_ends(tags)
            stats["permissive"] += 1
            out.write(f"{base}\t{cruise}\t{fileset}\t{vessel}\t{url}\t{gurl}\t{info['R2R-License']}\t"
                      f"{depart}\t{fx}\t{fh}\n")
    print(dict(stats), file=sys.stderr)


def cmd_grab(disc: Path, base: str) -> None:
    got_x = got_h = False
    with tarfile.open(fileobj=sys.stdin.buffer, mode="r|gz") as tf:
        for ti in tf:
            name = ti.name.lower()
            if ti.isfile() and name.endswith(".xmlcon") and not got_x:
                (disc / "probe" / f"{base}.xmlcon").write_bytes(tf.extractfile(ti).read())
                got_x = True
            elif ti.isfile() and name.endswith(".hex") and not got_h:
                (disc / "probe" / f"{base}.hex").write_bytes(tf.extractfile(ti).read())
                got_h = True
            if (got_x and got_h) or ti.offset_data + ti.size > PREFIX_LIMIT:
                break


def probe_cast(hex_bytes: bytes, cfg: dict, n_lo: int, n_hi: int) -> dict:
    lines = hex_bytes.splitlines()
    end = next(i for i, l in enumerate(lines) if l.rstrip() == b"*END*")
    width = 2 * cfg["bytes_per_scan"]
    o = 2 * cfg["byte_offset"]
    vals = []
    for raw in lines[end + 1:]:
        l = raw.strip()
        if len(l) == width:
            try:
                vals.append(int(l[o:o + 6], 16))
            except ValueError:
                pass
    if not vals:
        raise ValueError("no_scans")
    oor = sum(1 for v in vals if not n_lo <= v <= n_hi)
    return {"scans": len(vals), "min": min(vals), "max": max(vals), "median": statistics.median(vals),
            "distinct": len(set(vals)), "out_of_window_share": round(oor / len(vals), 4)}


def cmd_check(disc: Path) -> None:
    """Bag-level screen on the first cast only (build re-checks every cast)."""
    with (disc / "check.tsv").open("w") as out:
        for line in (disc / "perm.tsv").read_text().splitlines():
            base = line.split("\t")[0]
            x, h = disc / "probe" / f"{base}.xmlcon", disc / "probe" / f"{base}.hex"
            if not x.exists() or not h.exists():
                out.write(f"{base}\tno_probe\t\n")
                continue
            try:
                cfg = sbe911_config.parse_xmlcon(x.read_bytes())
                n_lo, n_hi, f0c = sbe911_config.physical_bounds(cfg)
            except Exception as exc:
                out.write(f"{base}\txmlcon:{exc}\t\n")
                continue
            try:
                st = probe_cast(h.read_bytes(), cfg, n_lo, n_hi)
            except Exception as exc:
                out.write(f"{base}\thex:{type(exc).__name__}\t\n")
                continue
            ok = st["out_of_window_share"] <= 0.01
            st.update(channel=cfg["frequency_channel"], serial=cfg["t_serial"], f_at_0c=round(f0c, 1))
            out.write(f"{base}\t{'ok' if ok else 'probe_cast_outside_physical_window'}\t"
                      f"{json.dumps(st, sort_keys=True)}\n")


def non_test_casts(disc: Path, base: str) -> int:
    """Count .hex payload files whose name lacks 'test' (file-info.txt)."""
    tags = r2r_bag.prefix_tag_files((disc / "heads" / f"{base}.gz").read_bytes())
    n = 0
    for line in tags["file-info.txt"].decode("utf-8", "replace").splitlines():
        parts = line.split("\t")
        if len(parts) == 4 and parts[2].lower().endswith(".hex") and "test" not in parts[2].lower().rsplit("/", 1)[-1]:
            n += 1
    return n


def cmd_select(disc: Path, sources_out: Path) -> None:
    perm = {l.split("\t")[0]: l.split("\t") for l in (disc / "perm.tsv").read_text().splitlines()}
    sizes = {}
    for line in (disc / "bag_sizes.tsv").read_text().splitlines():
        base, length = line.split("\t")
        if length.isdigit():
            sizes[base] = int(length)
    ok = [l.split("\t")[0] for l in (disc / "check.tsv").read_text().splitlines() if l.split("\t")[1] == "ok"]
    by_vessel = defaultdict(list)
    for base in ok:
        if not MIN_TAR_BYTES <= sizes.get(base, 0) <= MAX_TAR_BYTES:
            continue
        if non_test_casts(disc, base) < MIN_NON_TEST_CASTS:
            continue
        by_vessel[perm[base][3]].append(base)
    selected = []
    for vessel in sorted(by_vessel):
        # spread over years: earliest and latest eligible cruise by departure date
        bags = sorted(by_vessel[vessel], key=lambda b: (perm[b][7], b))
        n = len(bags)
        idx = list(range(n)) if n <= PER_VESSEL else \
            sorted({round(i * (n - 1) / (PER_VESSEL - 1)) for i in range(PER_VESSEL)})
        selected += [bags[i] for i in idx]
    selected.sort()
    with sources_out.open("w") as fh:
        fh.write("cruise_id\tfileset_id\tvessel\tdepart_date\tservice_url\tresolved_url\ttar_bytes\t"
                 "payload_oxum\ttagmanifest_md5\tlicense\n")
        for base in selected:
            p = perm[base]
            tags = r2r_bag.prefix_tag_files((disc / "heads" / f"{base}.gz").read_bytes())
            info = r2r_bag.parse_bag_info(tags["bag-info.txt"].decode("utf-8"))
            tmd5 = hashlib.md5(tags["tagmanifest-md5.txt"]).hexdigest()
            fh.write(f"{p[1]}\t{p[2]}\t{p[3]}\t{p[7]}\t{p[4]}\t{p[5]}\t{sizes[base]}\t{info['Payload-Oxum']}\t"
                     f"{tmd5}\t{p[6]}\n")
    eligible = sum(len(v) for v in by_vessel.values())
    print(f"check_ok={len(ok)} in_size_window={eligible} vessels={len(by_vessel)} selected={len(selected)} "
          f"tar_bytes={sum(sizes[b] for b in selected)}", file=sys.stderr)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["list", "globus", "permissive", "grab", "check", "select"])
    ap.add_argument("--disc-dir", type=Path, required=True)
    ap.add_argument("--exclude", type=Path)
    ap.add_argument("--base")
    ap.add_argument("--sources-out", type=Path)
    a = ap.parse_args()
    if a.command == "list":
        cmd_list(a.disc_dir, a.exclude)
    elif a.command == "globus":
        cmd_globus(a.disc_dir)
    elif a.command == "permissive":
        cmd_permissive(a.disc_dir)
    elif a.command == "grab":
        cmd_grab(a.disc_dir, a.base)
    elif a.command == "check":
        cmd_check(a.disc_dir)
    else:
        cmd_select(a.disc_dir, a.sources_out)


if __name__ == "__main__":
    main()
