# BOEM OGOR-A completion monthly gas production volume (uint32)

Operator-reported monthly production volumes of every producing well completion
on the Gulf of America Outer Continental Shelf, from the Bureau of Ocean Energy
Management (BOEM) OGOR-A (Oil and Gas Operations Report, Part A) production
records, 1947-2025.

- Source page: https://www.data.boem.gov/Main/OGOR-A.aspx
- Field definitions: https://www.data.boem.gov/Main/HtmlPage.aspx?page=ogorA
- License: US federal government work, public domain (17 U.S.C. 105). BOEM
  copyright page (https://www.boem.gov/about-boem/copyright-restrictions-and-permissions):
  "Generally, materials produced by federal agencies are in the public domain
  and may be reproduced without permission." The files are factual regulatory
  records compiled by BOEM.

## Resources

There are 33 delimited zips: `ogora1947-1979delimit.zip`,
`ogora1980-1989delimit.zip`, `ogora1990-1995delimit.zip`, and one file per
year from `ogora1996delimit.zip` to `ogora2025delimit.zip`. Together they are
198,625,176 bytes. Each zip holds one deflated text member
(`ogora<span>delimit.txt`): every field is double-quoted, there is no header,
and each row has 19 fields:

`LEASE_NUMBER, COMPLETION_NAME, PRODUCTION_DATE (YYYYMM), DAYS_ON_PROD,
PRODUCT_CODE, MON_O_PROD_VOL, MON_G_PROD_VOL, MON_WTR_PROD_VOL, API_WELL_NUMBER,
WELL_STAT_CD, AREA_BLOCK, OPERATOR_NUM, SORT_NAME, FIELD_NAME_CODE,
INJECTION_VOLUME, PROD_INTERVAL_CD, FIRST_PROD_DATE, UNIT_AGT_NUMBER,
UNIT_ALOC_SUFFIX`

The rolling current-year file `ogoradelimit.zip` (partial 2026, rewritten
daily) is excluded.

### Pinning and drift

BOEM republishes the yearly files when operators re-report. On 2026-12-16 the
Last-Modified stamps were 2026-11-03 for the decade files, 2026-12-01 for
1996-2006, and 2026-12-15 for 2007-2025. `resources.tsv` pins each file's
exact byte size and Last-Modified stamp. After the first download,
`checksums.sha256` pins one SHA-256 per zip. `download.sh` fails loudly in
three cases: the size differs, the GET response's Last-Modified differs, or a
pinned digest does not match. It never accepts republished content silently.
To refresh, re-pin deliberately and rebuild.

`download.sh` also rejects archives that are semantically invalid:
- more than one zip member, or a member with the wrong name;
- a CRC failure;
- a row without exactly 19 fields;
- a PRODUCTION_DATE outside the file's span.

## Output

The filter keeps producing completion-months of oil-well and gas-well
completions: DAYS_ON_PROD in 1..31 and PRODUCT_CODE `O` or `G`. All other rows
are counted in `filtered/<id>/ingest_stats.json` and excluded:
- DAYS_ON_PROD = 0 (about two thirds of all records);
- a blank DAYS_ON_PROD (13 records in 1983-1997, all with zero volumes;
  counted as `rows_days_blank`). Any other non-numeric value is fatal;
- `S` completions (service/injection wells: well status 04, injection volumes,
  essentially always zero gas);
- `U` (unknown), `T`, and any other code.

| series | role | type | content |
|---|---|---|---|
| `boem_ogora_completion_monthly_gas_volume_u32` | primary | uint32 LE | MON_G_PROD_VOL, gas mcf per completion-month |
| `boem_ogora_completion_monthly_oil_volume_u32` | primary | uint32 LE | MON_O_PROD_VOL, oil bbl per completion-month (same rows) |
| `boem_ogora_completion_days_on_prod_u8` | auxiliary | uint8 | DAYS_ON_PROD, row-aligned |

- There is one sample per production calendar year:
  `samples/<id>/<series>/<YYYY>.bin`.
- The decade files are split by the PRODUCTION_DATE year. A yearly file must
  hold only its own year.
- Years with fewer than 1,000 retained rows (the late 1940s and early 1950s)
  are dropped and listed in `ingest_stats.json`.
- Values keep the native file order, which is month-major (all completions for
  month 1, then month 2, and so on, by lease and completion within a month).
  Nothing is sorted.
- Volumes are native 9-digit zero-padded integers, stored unchanged. A
  non-numeric or signed volume on a retained row is fatal.

Properties seen in the 2025 file:
- 20,288 retained rows;
- gas: 2.4% zeros, median about 3k mcf, maximum 1.87M mcf, about 13% of
  values above 65535 (so the upper bytes are used);
- oil: maximum 861k bbl.

Gas and oil are different physical quantities (gas mcf versus liquid bbl) with
different zero structure (dry gas wells report zero oil), not symmetric
siblings.

## Realized build (2026-12-16 pins)

- 70 yearly samples per series, 1956-2025. Dropped years below 1,000 rows:
  1947-1955 (2 to 911 rows).
- 3,847,034 retained completion-months (3,849,177 kept rows minus 2,143 in
  dropped years) out of 8,982,554 parsed records: 2.26M oil-well (O) and
  1.58M gas-well (G) rows.
  Per-year sample sizes run from 1,866 (1956) to about 84k (1980s); the median
  is 58,763.
- Gas: 15,388,136 bytes. Zero fraction per year is 0.2% to 4.9%; the maximum
  is 6,102,223 mcf.
- Oil: 15,388,136 bytes. Zero fraction per year is 0.9% to 19.7% (dry gas
  wells); the maximum is 1,440,467 bbl.
- Days auxiliary: 3,847,034 bytes.
- Primary total: 30,776,272 bytes.
- Strict v2 (local run) found no corpus clone and no sibling clone. Nearest
  neighbors: gas to `sec_midas_cancels_u32` (fdist 0.20, d_bf 0.087); oil to
  `gutendex_download_count_u32` (fdist 0.27).
- `checksums.sha256` pins all 33 zip digests from the first download.

## Verification

`verify.sh` re-derives every sample with an independent quoted-line splitter
(it falls back to `csv` only for lines with embedded quotes) and checks:
- the bytes, sha256, min, max and zero counts match the re-derivation;
- the manifest totals match the realized output;
- the samples are row-aligned, and no stray files are present.

It rejects gas samples with fewer than 500 distinct values, more than 50%
zeros, or no value above 65535. It rejects oil samples with more than 80% zeros
or fewer than 500 distinct values. It also fails if there are fewer than 20
yearly samples.

## Scripts

- `download.sh`: curl into `.data/downloads/<id>/`, resumable, then validates
  the pins and the content.
- `build.sh`: local-only; checks the pins, then runs `scripts/ogora.py build`.
- `verify.sh`: runs `scripts/ogora.py verify`.
- Logs go to `.data/logs/<id>/{download,build,verify}.latest.log`.
