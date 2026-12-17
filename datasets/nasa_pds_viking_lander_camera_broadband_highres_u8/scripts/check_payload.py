#!/usr/bin/env python3
"""Download-time semantic checks.

  check_payload.py meta <download_dir> <sources.tsv>
      readme states the 6-bit x4 encoding; selection re-derived from both catalogs
      equals sources.tsv; every pinned MD5 equals the bundle manifest; every LID is
      in the data_raw collection inventory.
  check_payload.py products <download_dir> <sources.tsv>
      every product label parses, the Array_2D_Image ends exactly at EOF
      (offset + 512*N), the attached PDS3 label is present, and the embedded
      256-bin histogram matches the decoded image. Structurally invalid images fail
      the run; histogram mismatches are reported and fail the run only above 5% of
      products.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import vlcam  # noqa: E402


def check_meta(download_dir: Path, sources_path: Path) -> None:
    meta = download_dir / "meta"
    readme = (meta / "readme.txt").read_text(encoding="ascii", errors="replace")
    for needle in ("six-", "multiplied by 4", "unsigned bytes"):
        if needle not in readme:
            raise SystemExit(f"readme.txt lacks expected text {needle!r}")
    sources = vlcam.read_sources(sources_path)
    derived = []
    for lander in ("1", "2"):
        rows = vlcam.parse_catalog(meta / f"vl{lander}_catalog.csv")
        derived += [(r["lander"], r["file_name"]) for r in rows if vlcam.classify(r) == "keep"]
    if derived != [(s["lander"], s["file_name"]) for s in sources]:
        raise SystemExit("selection re-derived from catalogs differs from sources.tsv")
    md5 = {}
    for line in (meta / "urn-nasa-pds-vl_image_raw.md5").read_text(encoding="ascii").splitlines():
        if line.strip():
            digest, rel = line.split(None, 1)
            md5[rel.strip().replace("\\", "/")] = digest.lower()
    inventory = set()
    for line in (meta / "collection_data_raw_inventory.csv").read_text(encoding="ascii").splitlines():
        if line.startswith("P,"):
            inventory.add(line.split(",", 1)[1].split("::")[0].strip())
    base = vlcam.BASE_URL + "/"
    for s in sources:
        for kind in ("img", "xml"):
            url = s[f"{kind}_url"]
            if url != vlcam.image_url(s["lander"], s["file_name"], kind):
                raise SystemExit(f"unexpected URL {url}")
            if md5.get(url[len(base):]) != s[f"{kind}_md5"]:
                raise SystemExit(f"MD5 for {url} disagrees with bundle manifest")
        if s["logical_identifier"] not in inventory:
            raise SystemExit(f"{s['logical_identifier']} missing from data_raw inventory")
    print(f"meta_ok products={len(sources)} md5_manifest_entries={len(md5)} inventory_products={len(inventory)}")


def check_products(download_dir: Path, sources_path: Path) -> None:
    sources = vlcam.read_sources(sources_path)
    bad = []
    hist_mismatch = []
    report = []
    for s in sources:
        stem = s["file_name"][: -len(".img")]
        d = download_dir / "data_raw" / f"lander_{s['lander']}" / f"{stem[2]}xxx"
        img, xml = d / f"{stem}.img", d / f"{stem}.xml"
        try:
            label = vlcam.parse_label(xml)
            _, stats = vlcam.extract(img.read_bytes(), label, s)
        except Exception as exc:  # noqa: BLE001
            bad.append(f"{stem}: {exc}")
            continue
        if not stats["histogram_match"]:
            hist_mismatch.append(stem)
        report.append({"product": stem, **stats})
    (download_dir / "payload_check.jsonl").write_text("".join(json.dumps(r) + "\n" for r in report))
    non4 = sum(r["non_multiple_of_4"] for r in report)
    print(f"products_checked={len(report)} structural_failures={len(bad)} histogram_mismatch={len(hist_mismatch)}"
          f" non_multiple_of_4_values={non4}")
    for line in bad[:20]:
        print("FAIL", line)
    if hist_mismatch:
        print("histogram_mismatch_products", " ".join(hist_mismatch[:50]))
    if bad:
        raise SystemExit("structurally invalid products (MD5 matches upstream, so the layout rule needs fixing)")
    if len(hist_mismatch) > 0.05 * len(report):
        raise SystemExit("too many embedded-histogram mismatches: image offset/layout suspect")


def main() -> int:
    mode, download_dir, sources = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3])
    if mode == "meta":
        check_meta(download_dir, sources)
    elif mode == "products":
        check_products(download_dir, sources)
    else:
        raise SystemExit(f"unknown mode {mode}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
