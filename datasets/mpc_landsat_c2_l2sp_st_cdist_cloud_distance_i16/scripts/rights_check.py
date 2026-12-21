#!/usr/bin/env python3
"""Offline checks of the captured rights evidence (no network I/O).

download.sh fetches the documents with curl and runs these checks before any
raster is downloaded; build.sh and verify.sh re-run them on the saved files.

Subcommands (exit 0 = pass, 1 = fail):
  mpc <mpc_collection_landsat-c2-l2.json>
      Required, provenance only (NOT a grant). The Planetary Computer
      collection JSON: id landsat-c2-l2; providers NASA and USGS both carrying
      the 'licensor' role; summaries sci:doi listing 10.5066/P9OGBGM6 (Landsat
      8-9 OLI/TIRS C2 L2); summaries platform listing landsat-8 and landsat-9;
      item_assets.cdist raster:bands = one int16 band, nodata -9999, scale
      0.01, unit kilometer. The STAC 'license' value ('proprietary' at
      authoring time) and any rel=license links are printed for the record;
      the collection had NO rel=license link on 2026-12-21, so the grant comes
      from the USGS documents below.
  usgs <usgs_data_policy.html>
      Grant, option A: the USGS data policy page. Visible text must match
      r'public domain\\s*\\(\\s*such as landsat or aster\\s*\\)' AND contain
      'redistributed without restriction'.
  aws <usgs_landsat_open_data_registry.(html|yaml)>
      Grant, option B: the USGS-managed AWS Open Data Registry entry 'USGS
      Landsat'. Normalized text must contain 'there are no restrictions on
      landsat data downloaded from the usgs; it can be used or redistributed
      as desired' AND name the 'united states geological survey'.

download.sh requires 'mpc' plus at least one of 'usgs' / 'aws' to pass.
"""
from __future__ import annotations

import html
import json
import re
import sys

USGS_GRANT_RE = re.compile(r"public domain\s*\(\s*such as landsat or aster\s*\)")
USGS_PHRASE = "redistributed without restriction"
AWS_PHRASE = ("there are no restrictions on landsat data downloaded from the usgs; "
              "it can be used or redistributed as desired")
AWS_MANAGER = "united states geological survey"
L2_OLI_DOI = "10.5066/P9OGBGM6"


def normalized_text(raw: bytes) -> str:
    text = raw.decode("utf-8", errors="replace")
    text = re.sub(r"(?is)<(script|style|noscript)\b.*?</\1\s*>", " ", text)
    text = re.sub(r"(?s)<!--.*?-->", " ", text)
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def check_usgs(path: str) -> int:
    raw = open(path, "rb").read()
    lower = normalized_text(raw).lower()
    grant = USGS_GRANT_RE.search(lower)
    phrase = USGS_PHRASE in lower
    if grant and phrase:
        at = grant.start()
        print(f"usgs_grant_context: ...{lower[max(0, at - 200):at + 400]}...")
        print(f"usgs_check=ok file={path} bytes={len(raw)}")
        return 0
    print(f"usgs_check=FAIL file={path} grant={bool(grant)} phrase={phrase} head={lower[:300]!r}", file=sys.stderr)
    return 1


def check_aws(path: str) -> int:
    raw = open(path, "rb").read()
    text = normalized_text(raw)
    # The registry HTML embeds the YAML as a JSON string with literal "\n"
    # escapes; fold them to spaces before matching.
    lower = re.sub(r"\s+", " ", text.replace("\\n", " ")).lower()
    at = lower.find(AWS_PHRASE)
    manager = AWS_MANAGER in lower
    if at >= 0 and manager:
        print(f"aws_license_sentence: {lower[at:at + 330]}")
        print(f"aws_check=ok file={path} bytes={len(raw)} managed_by_usgs={manager}")
        return 0
    print(f"aws_check=FAIL file={path} phrase_found={at >= 0} managed_by_usgs={manager}", file=sys.stderr)
    return 1


def check_mpc(path: str) -> int:
    doc = json.load(open(path, encoding="utf-8"))
    problems = []
    if doc.get("id") != "landsat-c2-l2":
        problems.append(f"collection id {doc.get('id')!r}")
    providers = doc.get("providers", [])

    def licensor(tag: str) -> list:
        return [p for p in providers if tag in str(p.get("name", "")).upper() and "licensor" in (p.get("roles") or [])]

    nasa, usgs = licensor("NASA"), licensor("USGS")
    if not nasa or not usgs:
        problems.append(f"providers lack NASA and USGS licensors: {[(p.get('name'), p.get('roles')) for p in providers]}")
    summaries = doc.get("summaries", {})
    if L2_OLI_DOI not in (summaries.get("sci:doi") or []):
        problems.append(f"summaries sci:doi lacks {L2_OLI_DOI}: {summaries.get('sci:doi')}")
    platforms = summaries.get("platform") or []
    if "landsat-8" not in platforms or "landsat-9" not in platforms:
        problems.append(f"summaries platform lacks landsat-8/9: {platforms}")
    bands = ((doc.get("item_assets") or {}).get("cdist") or {}).get("raster:bands")
    if not isinstance(bands, list) or len(bands) != 1 or bands[0].get("data_type") != "int16" \
            or bands[0].get("nodata") != -9999 or abs(float(bands[0].get("scale", 0)) - 0.01) > 1e-12 \
            or bands[0].get("unit") != "kilometer":
        problems.append(f"item_assets.cdist raster:bands not 1 x int16 nodata -9999 scale 0.01 km: {bands}")
    if problems:
        for p in problems:
            print(f"mpc_check=FAIL {p}", file=sys.stderr)
        return 1
    lic_links = [l.get("href") for l in doc.get("links", []) if l.get("rel") == "license"]
    print(f"mpc_license_field={doc.get('license')!r} (not a grant) license_links={lic_links}")
    print(f"mpc_licensors NASA={[p['name'] for p in nasa]} USGS={[p['name'] for p in usgs]}")
    print(f"mpc_cdist_band={bands[0]}")
    print(f"mpc_check=ok file={path}")
    return 0


def main(argv: list[str]) -> int:
    checks = {"usgs": check_usgs, "aws": check_aws, "mpc": check_mpc}
    if len(argv) != 3 or argv[1] not in checks:
        print(__doc__, file=sys.stderr)
        return 2
    return checks[argv[1]](argv[2])


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
