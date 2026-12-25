"""Semantic validation of one downloaded PUBLIC_DISPATCHIS_<day>.zip.

Usage: validate_day.py <zip_path> <YYYYMMDD>

Fully decodes the daily archive with dispatchis.decode_day (every nested
5-minute zip CRC-checked, DISPATCH.CONSTRAINT version 5 required in every
report, END OF REPORT line counts, interval stamps inside the trading day,
row SETTLEMENTDATE = report interval, INTERVENTION in {0,1}, unique
CONSTRAINTID per interval, decimal (plain or E-notation) finite RHS/LHS). Exit 1 on failure.
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dispatchis  # noqa: E402


def main() -> int:
    path, day = sys.argv[1], sys.argv[2]
    try:
        decoded = dispatchis.decode_day(path, day)
    except Exception as exc:  # zipfile.BadZipFile, DecodeError, ValueError ...
        print(f"INVALID {day}: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    stats = dispatchis.day_stats(decoded)
    if stats["rows"] < 1000:
        print(f"INVALID {day}: only {stats['rows']} kept CONSTRAINT rows", file=sys.stderr)
        return 1
    print("valid " + json.dumps(stats, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
