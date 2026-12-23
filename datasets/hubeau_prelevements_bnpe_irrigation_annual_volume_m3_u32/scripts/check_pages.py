#!/usr/bin/env python3
"""Offline validation helpers for download.sh (stdlib json only, no network).

Subcommands:
  page  <file> <year> <page> <size>        validate one fetched page, print API count
  year  <dir> <year> <size> <expected>     validate a complete year, print row total
  license <conditions.html> <api_page.html> check the Etalab grant and BNPE provenance
  manifest <dir> <out.json> <first_year> <last_year> <size> <fields> <base_url>
"""
from __future__ import annotations

import hashlib
import html
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

REQUIRED_KEYS = (
    "code_ouvrage",
    "annee",
    "volume",
    "code_usage",
    "code_mode_obtention_volume",
    "code_statut_instruction",
    "code_statut_volume",
    "code_qualification_volume",
    "producteur_donnee",
)
OUVRAGE_RE = re.compile(r"^OPR\d{10}$")


def page_path(directory: Path, year: int, page: int) -> Path:
    return directory / f"chroniques_IRR_{year}_p{page:03d}.json"


def load_page(path: Path, year: int, page: int, size: int) -> tuple[int, list[dict]]:
    doc = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(doc, dict) or "count" not in doc or "data" not in doc:
        raise SystemExit(f"{path}: not a Hub'Eau result object")
    count = doc["count"]
    data = doc["data"]
    if not isinstance(count, int) or count <= 0:
        raise SystemExit(f"{path}: invalid count {count!r}")
    if not isinstance(data, list):
        raise SystemExit(f"{path}: data is not a list")
    pages = (count + size - 1) // size
    if page > pages:
        raise SystemExit(f"{path}: page {page} beyond last page {pages}")
    expected_len = size if page < pages else count - size * (pages - 1)
    if len(data) != expected_len:
        raise SystemExit(f"{path}: {len(data)} rows, expected {expected_len} (count={count})")
    for row in data:
        missing = [key for key in REQUIRED_KEYS if key not in row]
        if missing:
            raise SystemExit(f"{path}: row missing keys {missing}: {row}")
        if row["annee"] != year:
            raise SystemExit(f"{path}: row year {row['annee']!r} != {year}")
        if row["code_usage"] != "IRR":
            raise SystemExit(f"{path}: row usage {row['code_usage']!r} != IRR")
        if not isinstance(row["code_ouvrage"], str) or not OUVRAGE_RE.match(row["code_ouvrage"]):
            raise SystemExit(f"{path}: bad code_ouvrage {row['code_ouvrage']!r}")
        volume = row["volume"]
        if volume is not None and (isinstance(volume, bool) or not isinstance(volume, (int, float))):
            raise SystemExit(f"{path}: non-numeric volume {volume!r}")
    return count, data


def cmd_page(args: list[str]) -> None:
    path, year, page, size = Path(args[0]), int(args[1]), int(args[2]), int(args[3])
    count, _ = load_page(path, year, page, size)
    print(count)


def cmd_year(args: list[str]) -> None:
    directory, year, size, expected = Path(args[0]), int(args[1]), int(args[2]), int(args[3])
    first = page_path(directory, year, 1)
    count, _ = load_page(first, year, 1, size)
    pages = (count + size - 1) // size
    total = 0
    seen: set[str] = set()
    for page in range(1, pages + 1):
        page_count, data = load_page(page_path(directory, year, page), year, page, size)
        if page_count != count:
            raise SystemExit(f"year {year}: count drift between pages ({page_count} vs {count})")
        for row in data:
            key = json.dumps(row, sort_keys=True, ensure_ascii=True)
            if key in seen:
                raise SystemExit(f"year {year}: exact duplicate row across pages (unstable paging?): {key}")
            seen.add(key)
        total += len(data)
    extra = page_path(directory, year, pages + 1)
    if extra.exists():
        raise SystemExit(f"year {year}: unexpected extra page file {extra}")
    if total != count:
        raise SystemExit(f"year {year}: collected {total} rows != API count {count}")
    if expected > 0 and count != expected:
        raise SystemExit(f"year {year}: API count {count} != pinned count {expected}")
    print(total)


def flatten_html(path: Path) -> str:
    text = path.read_text(encoding="utf-8", errors="replace")
    text = html.unescape(re.sub(r"<[^>]+>", " ", text))
    return re.sub(r"\s+", " ", text)


def cmd_license(args: list[str]) -> None:
    conditions = flatten_html(Path(args[0]))
    api_page = flatten_html(Path(args[1]))
    needles = (
        "licence ouverte Etalab",
        "librement et gratuitement utilisables et réutilisables, y compris dans un but commercial",
    )
    for needle in needles:
        if needle.lower() not in conditions.lower():
            raise SystemExit(f"conditions page lacks expected licence text: {needle!r}")
    for needle in ("Banque Nationale des Prélèvements quantitatifs en Eau", "redevance"):
        if needle.lower() not in api_page.lower():
            raise SystemExit(f"API page lacks expected provenance text: {needle!r}")
    print("license_ok=1 license=Licence-Ouverte-Etalab provenance=BNPE")


def cmd_manifest(args: list[str]) -> None:
    directory, out = Path(args[0]), Path(args[1])
    first_year, last_year, size = int(args[2]), int(args[3]), int(args[4])
    fields, base_url = args[5], args[6]
    years = {}
    for year in range(first_year, last_year + 1):
        count, _ = load_page(page_path(directory, year, 1), year, 1, size)
        pages = (count + size - 1) // size
        files = []
        for page in range(1, pages + 1):
            path = page_path(directory, year, page)
            raw = path.read_bytes()
            files.append(
                {
                    "file": path.name,
                    "bytes": len(raw),
                    "sha256": hashlib.sha256(raw).hexdigest(),
                    "fetched_utc": datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat(timespec="seconds"),
                }
            )
        years[str(year)] = {"api_count": count, "pages": pages, "files": files}
    doc = {
        "endpoint": base_url,
        "query": {"code_usage": "IRR", "size": size, "fields": fields},
        "manifest_written_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "years": years,
        "total_rows": sum(entry["api_count"] for entry in years.values()),
        "total_bytes": sum(f["bytes"] for entry in years.values() for f in entry["files"]),
    }
    out.write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"retrieval_manifest rows={doc['total_rows']} bytes={doc['total_bytes']}")


def main() -> None:
    commands = {"page": cmd_page, "year": cmd_year, "license": cmd_license, "manifest": cmd_manifest}
    if len(sys.argv) < 2 or sys.argv[1] not in commands:
        raise SystemExit(__doc__)
    commands[sys.argv[1]](sys.argv[2:])


if __name__ == "__main__":
    main()
