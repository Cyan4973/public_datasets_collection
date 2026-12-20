#!/usr/bin/env python3
"""Resolve the pinned photo list (sources.tsv) for this recipe.

Run once by the recipe author; download.sh only consumes sources.tsv.
All network I/O goes through curl (subprocess).  Usage:

    python3 discover.py --out sources.tsv --cache /tmp/autocollect/<id>/discover

Selection (deterministic given the upstream state on the discovery date):
  * iNaturalist API v1 /observations, photo_license=cc0, quality_grade=research,
    created_on=<date> for the 1st and 15th of every month of 2025 (24 dates),
    order_by=id asc with id_above keyset paging, per_page=200.
  * at most one photo per observation and one per observer (user id) overall;
    taxa in genus Homo are skipped.
  * the photo itself must carry license_code == "cc0" (per-photo license),
    must not be hidden or flagged, its API url must end in /square.jpg (so the
    original is original.jpg; legacy .jpeg/.png uploads are excluded), and its
    original_dimensions must be 1536x2048 or 2048x1536.
  * a 32 KiB range GET of original.jpg must parse as baseline SOF0, 8-bit,
    three components with sampling Y 2x2 / Cb 1x1 / Cr 1x1, frame size equal to
    the API dimensions, and DQT tables 0 and 1 byte-identical to the pinned
    iNaturalist q95 pipeline tables below (libjpeg quality-95 standard tables).
  * the S3 ETag must be a plain MD5 (single-part upload); size and ETag are
    pinned.
  * the first PER_DATE qualifying photos of each date are kept.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "scripts"))
import jpegcoef  # noqa: E402
from inat_regime import PINNED_CHROMA_DQT, PINNED_LUMA_DQT  # noqa: E402

API = "https://api.inaturalist.org/v1/observations"
S3 = "https://inaturalist-open-data.s3.amazonaws.com/photos/{pid}/original.jpg"
UA = "openzl-public-datasets-inat-discovery/1.0"
DATES = [f"2025-{m:02d}-{d:02d}" for m in range(1, 13) for d in (1, 15)]
PER_DATE = 4
DIMS = {(1536, 2048), (2048, 1536)}


def curl(url: str, extra: list[str] | None = None) -> bytes:
    cmd = ["curl", "-fsS", "--retry", "5", "--retry-delay", "3", "--max-time", "120",
           "-A", UA] + (extra or []) + [url]
    for attempt in range(4):
        r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if r.returncode == 0:
            return r.stdout
        time.sleep(5 * (attempt + 1))
    raise RuntimeError(f"curl failed {url}: {r.stderr.decode()[:200]}")


def range_head(pid: int, cache: Path) -> tuple[bytes, int, str]:
    """32 KiB range GET of original.jpg (cached). Returns (bytes, total_size, etag);
    unreachable objects return (b"", 0, "") and are rejected by the caller."""
    hdr_path = cache / f"{pid}.hdr"
    body_path = cache / f"{pid}.head32k"
    if not body_path.exists():
        tmp_b, tmp_h = body_path.with_suffix(".tmpb"), hdr_path.with_suffix(".tmph")
        r = subprocess.run(["curl", "-fsS", "--retry", "5", "--retry-delay", "3", "--max-time", "120",
                            "-A", UA, "-r", "0-32767", "-D", str(tmp_h), "-o", str(tmp_b),
                            S3.format(pid=pid)], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if r.returncode != 0:
            tmp_h.write_text("")
            tmp_b.write_bytes(b"")
        tmp_h.replace(hdr_path)
        tmp_b.replace(body_path)
    headers = hdr_path.read_text(errors="replace").lower()
    m = re.search(r"content-range: bytes 0-\d+/(\d+)", headers)
    e = re.search(r'etag: "([^"]+)"', headers)
    if not m or not e:
        return b"", 0, ""
    return body_path.read_bytes(), int(m.group(1)), e.group(1)


def api_candidates(obs: dict) -> list[tuple[int, dict]]:
    """Photos of one observation passing the API-level filters, in position order."""
    out = []
    for op in sorted(obs.get("observation_photos", []), key=lambda x: x.get("position", 0)):
        p = op.get("photo") or {}
        dims = p.get("original_dimensions") or {}
        if p.get("license_code") != "cc0" or p.get("hidden") or p.get("flags"):
            continue
        if not str(p.get("url", "")).endswith("/square.jpg"):
            continue
        if (dims.get("width"), dims.get("height")) not in DIMS:
            continue
        out.append((int(p["id"]), dims))
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--cache", required=True)
    args = ap.parse_args()
    luma = PINNED_LUMA_DQT
    chroma = PINNED_CHROMA_DQT
    assert len(luma) == 64 and len(chroma) == 64
    cache = Path(args.cache)
    cache.mkdir(parents=True, exist_ok=True)
    used_users: set[int] = set()
    rows = []
    stats = {"api_pages": 0, "obs_seen": 0, "photo_candidates": 0, "header_checked": 0,
             "rejected_header": {}}
    for date in DATES:
        kept = 0
        id_above = 0
        while kept < PER_DATE:
            url = (f"{API}?photo_license=cc0&quality_grade=research&created_on={date}"
                   f"&order_by=id&order=asc&per_page=200&id_above={id_above}")
            page_path = cache / f"api_{date}_{id_above}.json"
            if page_path.exists():
                page = json.loads(page_path.read_text())
            else:
                time.sleep(1.1)
                raw = curl(url)
                page = json.loads(raw)
                page_path.write_bytes(raw)
            stats["api_pages"] += 1
            results = page.get("results", [])
            if not results:
                raise RuntimeError(f"date {date} exhausted with {kept} photos")
            # Prefetch header ranges in parallel (cache only; selection stays sequential).
            prefetch = [pid for obs in results for pid, _ in api_candidates(obs)]
            with ThreadPoolExecutor(max_workers=8) as ex:
                list(ex.map(lambda pid: range_head(pid, cache), prefetch))
            for obs in results:
                id_above = max(id_above, obs["id"])
                if kept >= PER_DATE:
                    break
                stats["obs_seen"] += 1
                user = obs.get("user") or {}
                uid = user.get("id")
                if uid is None or uid in used_users:
                    continue
                taxon = obs.get("taxon") or {}
                tname = taxon.get("name") or ""
                if tname == "Homo" or tname.startswith("Homo "):
                    continue
                for pid, dims in api_candidates(obs):
                    stats["photo_candidates"] += 1
                    head, size, etag = range_head(pid, cache)
                    stats["header_checked"] += 1
                    reason = None
                    try:
                        info = jpegcoef.parse_headers(head)
                        jpegcoef.check_baseline(info)
                        sof = info["sof"]
                        comps = [(c["h"], c["v"]) for c in sof["components"]]
                        if comps != [(2, 2), (1, 1), (1, 1)]:
                            reason = "sampling"
                        elif (sof["width"], sof["height"]) != (dims["width"], dims["height"]):
                            reason = "dims"
                        elif info["dqt"].get(0) != (0, luma) or info["dqt"].get(1) != (0, chroma):
                            reason = "dqt"
                        elif [c["tq"] for c in sof["components"]] != [0, 1, 1]:
                            reason = "tq"
                        elif not re.fullmatch(r"[0-9a-f]{32}", etag):
                            reason = "multipart_etag"
                    except jpegcoef.JpegError as exc:
                        reason = "parse:" + str(exc).split()[0]
                    if reason:
                        stats["rejected_header"][reason] = stats["rejected_header"].get(reason, 0) + 1
                        continue
                    used_users.add(uid)
                    rows.append({
                        "photo_id": pid, "observation_id": obs["id"], "created_on": date,
                        "observer_login": user.get("login", ""), "taxon_name": tname,
                        "iconic_taxon": taxon.get("iconic_taxon_name") or "",
                        "width": dims["width"], "height": dims["height"],
                        "size_bytes": size, "md5": etag, "dri": info["dri"],
                        "url": S3.format(pid=pid),
                    })
                    kept += 1
                    print(f"keep {date} photo={pid} obs={obs['id']} {dims['width']}x{dims['height']} "
                          f"size={size} taxon={tname}", flush=True)
                    break
    cols = ["photo_id", "observation_id", "created_on", "observer_login", "taxon_name",
            "iconic_taxon", "width", "height", "size_bytes", "md5", "dri", "url"]
    with open(args.out, "w") as fh:
        fh.write("\t".join(cols) + "\n")
        for r in rows:
            fh.write("\t".join(str(r[c]).replace("\t", " ") for c in cols) + "\n")
    print(json.dumps(stats, indent=1))
    print(f"rows={len(rows)} bytes={sum(r['size_bytes'] for r in rows)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
