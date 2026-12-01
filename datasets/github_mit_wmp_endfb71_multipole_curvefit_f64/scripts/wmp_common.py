"""Shared constants and the nuclides.md parser for the WMP curvefit recipe."""
from __future__ import annotations

import re
from pathlib import Path

DATASET_ID = "github_mit_wmp_endfb71_multipole_curvefit_f64"
SERIES_ID = "wmp_curvefit_f64"
TARBALL = "WMP_Library_v1.1.tar.gz"
TARBALL_BYTES = 12235448
TARBALL_SHA256 = "496cf9bffe47f5f99f3dc4d5e385ea7e8dc00c847dcc29d086f5eebf38493573"
MEMBER_PREFIX = "WMP_Library/"
EXPECTED_NUCLIDES = 423
EXPECTED_VALUES = 1233804

ROW = re.compile(
    r"^\|\s*(?P<name>[A-Za-z]+\d+(?:_m\d+)?)\s*\|\s*(?P<file>\d{6}(?:m\d+)?\.h5)\s*\|"
    r"\s*\[(?P<emin>[^,\]]+),\s*(?P<emax>[^\]]+)\]\s*\|\s*(?P<poles>\d+)\s*\|"
    r"\s*(?P<windows>\d+)\s*\|\s*(?P<cf>\d+)\s*\|\s*$"
)


def parse_nuclides_md(path: Path) -> dict[str, dict]:
    """Map member file name (e.g. '092235.h5') to its nuclides.md row."""
    rows: dict[str, dict] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        m = ROW.match(line.strip())
        if not m:
            continue
        fn = m.group("file")
        if fn in rows:
            raise SystemExit(f"duplicate nuclides.md row for {fn}")
        rows[fn] = {
            "nuclide": m.group("name"),
            "e_min": float(m.group("emin")),
            "e_max": float(m.group("emax")),
            "poles": int(m.group("poles")),
            "windows": int(m.group("windows")),
            "cf_order": int(m.group("cf")),
        }
    if len(rows) != EXPECTED_NUCLIDES:
        raise SystemExit(f"nuclides.md lists {len(rows)} nuclides, expected {EXPECTED_NUCLIDES}")
    return rows


def sample_name(member_file: str, nuclide: str) -> str:
    return f"{member_file[:-3]}_{nuclide}.bin"
