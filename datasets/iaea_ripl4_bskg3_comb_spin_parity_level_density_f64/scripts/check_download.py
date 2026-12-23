#!/usr/bin/env python3
"""Semantic download check: every zXXX.tab is ASCII, opens with the RIPL banner for its own Z,
and has one positive- and one negative-parity banner per nucleus. LICENSE.md must carry the
CC BY 4.0 grant for RIPL-4 numerical data; the readme must document the e9.2 table format."""
from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ripl_common as rc  # noqa: E402


def main() -> int:
    dl = Path(sys.argv[1])
    recipe = Path(__file__).resolve().parent.parent
    lic = (dl / "LICENSE.md").read_text(encoding="utf-8")
    if "Creative Commons Attribution 4.0 International (CC BY 4.0)" not in lic or "RIPL-4 numerical data --> CC BY 4.0" not in lic:
        raise SystemExit("LICENSE.md lacks the CC BY 4.0 grant for RIPL-4 numerical data")
    readme = (dl / "bskg3-comb-tab.readme").read_text(encoding="ascii")
    if "(f7.2,f7.3,1x,1p,53e9.2)" not in readme or "7677 nuclei" not in readme:
        raise SystemExit("bskg3-comb-tab.readme does not document the expected format")
    nuclei = 0
    for f in rc.load_files(recipe):
        data = (dl / f["name"]).read_bytes()
        try:
            text = data.decode("ascii")
        except UnicodeDecodeError:
            raise SystemExit(f"{f['name']}: not ASCII") from None
        pos = re.findall(r"Z=\s*(\d+) A=\s*(\d+): Positive-Parity", text)
        neg = re.findall(r"Z=\s*(\d+) A=\s*(\d+): Negative-Parity", text)
        if not pos or pos != neg or {int(z) for z, _ in pos} != {f["z"]}:
            raise SystemExit(f"{f['name']}: parity banners inconsistent or wrong Z")
        nuclei += len(pos)
    if nuclei != rc.EXPECTED_NUCLEI:
        raise SystemExit(f"{nuclei} nuclei across files, expected {rc.EXPECTED_NUCLEI}")
    print(f"download semantic check ok: {rc.EXPECTED_FILES} files, {nuclei} nuclei, license CC BY 4.0")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
