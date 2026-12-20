# census_cbp_county_naics_annual_payroll_kusd_u32

US Census Bureau **County Business Patterns (CBP)**, NAICS era 1998-2023:
the `ap` column (annual payroll, thousands of US dollars) of every published
county x NAICS-code row, one **uint32 little-endian** sample per
reference-year county file (`cbpYYco.zip` -> `cbpYYco.txt`), in published row
order.

## Source and license

- Files: `https://www2.census.gov/programs-surveys/cbp/datasets/<YYYY>/cbp<YY>co.zip`,
  26 zips, 387,401,664 bytes. Each holds a single deflated CSV of 105-187 MB.
  Pins (zip size, member name, member size, CRC32, exact header) are in
  `scripts/resources.tsv`. `discover.py` regenerates that table from HEAD and
  range requests only.
- License: the Census Bureau's own catalog metadata for CBP
  (`https://api.census.gov/data/2021/cbp.json`) declares
  `license = https://creativecommons.org/publicdomain/zero/1.0/` and
  `rights = public`. CBP is also a US Government work (17 U.S.C. 105).
  Cite the U.S. Census Bureau as the source.

## Material

Each county block starts with the all-sector total `------` and descends
through the 2-digit sectors and the 3-, 4- and 5-digit levels down to 6-digit
industries. Rows are kept in published order: state, county, then the NAICS
hierarchy. Statewide `fipscty=999` rows stay where they appear. When one
industry dominates its parent, its value repeats down the hierarchy. That
structure is part of the material, so rows are never sorted or deduplicated.

Only `ap` is emitted. `emp`, `qp1`, `est` and the size-class counts measure
other quantities and are not collected.

## Header drift (handled by case-insensitive column names)

| years     | flag columns                         | notes                      |
|-----------|--------------------------------------|----------------------------|
| 1998-2006 | `empflag` only                       |                            |
| 2007-2017 | `empflag`, `emp_nf`, `qp1_nf`, `ap_nf` | 2015 headers are UPPERCASE |
| 2018-2023 | `emp_nf`, `qp1_nf`, `ap_nf`          | 2020+ drop censtate/cencty |

Line endings are CRLF or LF depending on the year. Three member names are
capitalised: `Cbp02co.txt`, `Cbp07co.txt` and `Cbp08co.txt`.

## Missing-value policy

Withheld cells are published as `ap=0` but are not real zeros. They are
dropped and counted per flag in `index/<id>/build_report.json`:

- 1998-2006: a non-empty `empflag` (letter A-M) means the row is withheld.
- 2007-2023: `ap_nf` D, S or N means the row is withheld. G, H and J
  (noise-infusion levels) are kept, also when `empflag` is set.
- A withheld row with `ap != 0`, an unknown flag, a non-integer `ap` or a
  malformed row is fatal.
- Unflagged zeros are kept (the full build found none in any year).

Realized accounting (full build, identical in the verify log):

| years     | rows/file   | kept/file   | dropped                                   |
|-----------|-------------|-------------|-------------------------------------------|
| 1998-2006 | 2.16-2.20 M | 0.70-0.73 M | 66-68% (`empflag` A-M; A and B dominate)   |
| 2007-2014 | 2.13-2.22 M | 0.82-0.93 M | 58-61% (`ap_nf` D)                         |
| 2015-2016 | 2.12-2.13 M | 0.96 M      | 55% (`ap_nf` D; 14 `S` in 2015)            |
| 2017      | 1.09 M      | 0.96 M      | 12% (`ap_nf` S)                            |
| 2018-2023 | 1.08-1.10 M | all         | none                                       |

From 2017 Census stopped printing the fully withheld rows at all, which is why
the files halve in row count. After the drop, every year follows the same
convention: withheld cells are absent from the sample, never zero.

## Width honesty

Over the full build: 22,732,785 values, the maximum per year is 123,783,190
(1998) up to 339,413,027 (2023), and the median per year is 2,074-3,492. The
share of values above 65,535 per year:

1998 4.86%, 1999 5.19%, 2000 5.53%, 2001 5.68%, 2002 5.72%, 2003 5.90%,
2004 6.10%, 2005 6.60%, 2006 6.96%, 2007 5.32%, 2008 5.76%, 2009 5.59%,
2010 5.70%, 2011 5.94%, 2012 6.27%, 2013 6.46%, 2014 6.74%, 2015 6.42%,
2016 6.53%, 2017 6.79%, 2018 6.66%, 2019 6.90%, 2020 6.92%, 2021 7.35%,
2022 7.83%, 2023 8.22%. Overall: 1,453,221 values, 6.39%.

In 2023 the values above 65,535 come from every NAICS level: county totals
2.9%, 2-digit sectors 13.1%, 3-digit 18.7%, 4-digit 22.3%, 5-digit 21.5% and
6-digit 21.5%. They are the large counties throughout their hierarchy. The
2023 maximum is the all-sector total of New York County, NY (36-061). Values
need up to 29 bits, so a 16-bit type would truncate them. About 94% of the
stream, however, sits below 2^16.

## Scripts

- `download.sh`: resumable curl of the 26 zips. For each zip it checks the
  size, the single member name, the member size and CRC32 (central directory
  and a full inflate) and the exact header, then parses every row under the
  policy. It also writes `SHA256SUMS`.
- `build.sh`: runs the self-test on synthetic zips (all three header eras plus
  fatal cases), then streams the members and writes
  `samples/<id>/ap_kusd_u32/cbp<YYYY>co.bin`, `index/<id>/samples.jsonl` and
  `build_report.json`.
- `verify.sh`: independent re-derivation. It reads each member as one buffer,
  checks its own CRC32, splits fields by hand without the csv module, and
  compares the result byte for byte. It also checks the index fields, the
  26-year set, constancy, the <80% fill rule, the floors and the manifest
  totals.
