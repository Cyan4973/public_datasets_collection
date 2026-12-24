#!/usr/bin/env python3
"""Semantic validation of the pinned R2R CTD BagIt bags (used by download.sh).

head: before the full fetch, read the 64 KB gzip prefix of a bag and require
      bag-info.txt to declare PDM 1.0 / CC0 1.0 for the right cruise, fileset,
      device type (ctd), model (SBE 911plus), format 100073 and raw process
      type, and the md5 of tagmanifest-md5.txt to equal the pinned value.
      A non-gzip body (Globus staging / HTML error page) fails the head check
      so download.sh can retry it.
bags: stream every downloaded bag (no extraction) and check the tag files
      against tagmanifest-md5.txt, the exact payload member set and every
      payload md5 against manifest-md5.txt, Payload-Oxum, and that the bag
      carries Sea-Bird SBE 9 .hex casts with .XMLCON configurations.
"""
from __future__ import annotations

import argparse
import hashlib
import sys
import tarfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import r2r_bag  # noqa: E402

# Filesets pinned by the accepted r2r_sbe911plus_ctd_eco_fluorometer_ad_codes_u16
# recipe; this recipe must never reuse them (same .hex files at another column).
EXCLUDED_FILESETS = frozenset("""
111320 115578 119536 123117 126084 126415 127617 129440 130004 136374 137025
140440 145758 146180 147346 147358 148330 153703 153828 153972 161829 163391
165957 166776 166860 167739 168736 169293 169543 170594 170940
""".split())


def read_sources(path: Path) -> list[dict[str, str]]:
    lines = path.read_text().splitlines()
    cols = lines[0].split("\t")
    return [dict(zip(cols, line.split("\t"))) for line in lines[1:] if line.strip()]


def fail(msg: str) -> None:
    print(f"ERROR {msg}", file=sys.stderr)
    sys.exit(1)


def cmd_head(head: Path, cruise: str, fileset: str, tagmanifest_md5: str) -> None:
    if fileset in EXCLUDED_FILESETS:
        fail(f"{cruise}/{fileset}: fileset is pinned by the fluorometer recipe; excluded")
    raw = head.read_bytes()
    if raw[:2] != b"\x1f\x8b":
        fail(f"{cruise}/{fileset}: head is not gzip (Globus staging / HTML error page?)")
    tags = r2r_bag.prefix_tag_files(raw)
    missing = [t for t in r2r_bag.TAG_FILES if t not in tags]
    if missing:
        fail(f"{cruise}/{fileset}: tag files missing from head: {missing}")
    info = r2r_bag.parse_bag_info(tags["bag-info.txt"].decode("utf-8"))
    problems = r2r_bag.check_bag_info(info, cruise, fileset)
    if problems:
        fail(f"{cruise}/{fileset}: bag-info rejected: {problems}")
    got = hashlib.md5(tags["tagmanifest-md5.txt"]).hexdigest()
    if got != tagmanifest_md5:
        fail(f"{cruise}/{fileset}: tagmanifest md5 {got} != pinned {tagmanifest_md5}")
    print(f"head_ok bag={cruise}/{fileset} license={info['R2R-License']!r}")


def check_bag(args: tuple[str, dict[str, str]]) -> tuple[str, str]:
    bag_dir, src = args
    cruise, fileset = src["cruise_id"], src["fileset_id"]
    path = Path(bag_dir) / f"{cruise}_{fileset}_ctd.tar.gz"
    contents: dict[str, bytes] = {}
    data_md5: dict[str, str] = {}
    data_bytes = 0
    n_hex = n_xml = n_sbe9 = 0
    root = f"{cruise}/{fileset}/"
    try:
        with tarfile.open(path, mode="r|gz") as tf:
            for ti in tf:
                if not ti.isfile():
                    continue
                if not ti.name.startswith(root):
                    return cruise, f"FAIL member outside bag root: {ti.name}"
                rel = ti.name[len(root):]
                fh = tf.extractfile(ti)
                if not rel.startswith("data/"):
                    contents[rel] = fh.read()
                    continue
                h = hashlib.md5()
                first = b""
                while True:
                    chunk = fh.read(1 << 20)
                    if not chunk:
                        break
                    if not first:
                        first = chunk[:200]
                    h.update(chunk)
                if rel in data_md5:
                    return cruise, f"FAIL duplicate member {rel}"
                data_md5[rel] = h.hexdigest()
                data_bytes += ti.size
                low = rel.lower()
                if low.endswith(".hex"):
                    n_hex += 1
                    if first.startswith(b"* Sea-Bird SBE 9 Data File:"):
                        n_sbe9 += 1
                elif low.endswith(".xmlcon"):
                    n_xml += 1
    except (tarfile.TarError, EOFError, OSError) as exc:
        return cruise, f"FAIL unreadable tar.gz: {type(exc).__name__}: {exc}"
    return cruise, _finish(src, contents, data_md5, data_bytes, n_hex, n_xml, n_sbe9)


def _finish(src, contents, data_md5, data_bytes, n_hex, n_xml, n_sbe9) -> str:
    if src["fileset_id"] in EXCLUDED_FILESETS:
        return "FAIL fileset pinned by the fluorometer recipe"
    for t in r2r_bag.TAG_FILES:
        if t not in contents:
            return f"FAIL missing tag file {t}"
    if hashlib.md5(contents["tagmanifest-md5.txt"]).hexdigest() != src["tagmanifest_md5"]:
        return "FAIL tagmanifest md5 differs from pinned value"
    tagman = r2r_bag.parse_md5_manifest(contents["tagmanifest-md5.txt"].decode("utf-8"))
    for name, md5 in tagman.items():
        if name not in contents or hashlib.md5(contents[name]).hexdigest() != md5:
            return f"FAIL tag file md5 mismatch {name}"
    info = r2r_bag.parse_bag_info(contents["bag-info.txt"].decode("utf-8"))
    problems = r2r_bag.check_bag_info(info, src["cruise_id"], src["fileset_id"])
    if problems:
        return f"FAIL bag-info {problems}"
    if info.get("R2R-License") != src["license"]:
        return "FAIL license differs from sources.tsv"
    manifest = r2r_bag.parse_md5_manifest(contents["manifest-md5.txt"].decode("utf-8"))
    if set(manifest) != set(data_md5):
        extra = sorted(set(data_md5) - set(manifest))[:3]
        missing = sorted(set(manifest) - set(data_md5))[:3]
        return f"FAIL payload member set differs extra={extra} missing={missing}"
    bad = [p for p in manifest if manifest[p] != data_md5[p]]
    if bad:
        return f"FAIL payload md5 mismatch {bad[:3]}"
    oxum = f"{data_bytes}.{len(data_md5)}"
    if oxum != info.get("Payload-Oxum") or oxum != src["payload_oxum"]:
        return f"FAIL Payload-Oxum {oxum} != {info.get('Payload-Oxum')} / {src['payload_oxum']}"
    if n_hex == 0 or n_xml == 0 or n_sbe9 == 0:
        return f"FAIL no SBE 9 hex casts (hex={n_hex} xmlcon={n_xml} sbe9={n_sbe9})"
    return f"OK members={len(data_md5)} bytes={data_bytes} hex={n_hex} sbe9_hex={n_sbe9} xmlcon={n_xml}"


def cmd_bags(bag_dir: Path, sources: Path, report: Path, jobs: int) -> None:
    srcs = read_sources(sources)
    with ProcessPoolExecutor(max_workers=jobs) as ex:
        results = list(ex.map(check_bag, [(str(bag_dir), s) for s in srcs]))
    failures = 0
    with report.open("w") as fh:
        fh.write("cruise_id\tfileset_id\tresult\n")
        for src, (_, res) in zip(srcs, results):
            fh.write(f"{src['cruise_id']}\t{src['fileset_id']}\t{res}\n")
            print(f"validate bag={src['cruise_id']}/{src['fileset_id']} {res}")
            if not res.startswith("OK"):
                failures += 1
    if failures:
        fail(f"{failures} bag(s) failed validation (see {report})")
    print(f"all {len(srcs)} bags validated")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["head", "bags"])
    ap.add_argument("--head", type=Path)
    ap.add_argument("--cruise")
    ap.add_argument("--fileset")
    ap.add_argument("--tagmanifest-md5")
    ap.add_argument("--bag-dir", type=Path)
    ap.add_argument("--sources", type=Path)
    ap.add_argument("--report", type=Path)
    ap.add_argument("--jobs", type=int, default=4)
    a = ap.parse_args()
    if a.command == "head":
        cmd_head(a.head, a.cruise, a.fileset, a.tagmanifest_md5)
    else:
        cmd_bags(a.bag_dir, a.sources, a.report, a.jobs)


if __name__ == "__main__":
    main()
