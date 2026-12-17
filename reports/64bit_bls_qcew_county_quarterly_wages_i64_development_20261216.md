# BLS QCEW county quarterly wages int64 development

## Outcome

Accepted `bls_qcew_county_quarterly_wages_i64` from the pinned BLS Quarterly Census of Employment and Wages (QCEW) 2024 NAICS-based quarterly by-area archive.

The recipe emits two primary series per county:
- `total_qtrly_wages_i64`: total wages paid in the quarter by all UI-covered establishments;
- `taxable_qtrly_wages_i64`: the part of those wages subject to state unemployment-insurance tax.

Both are native whole-dollar integers stored as little-endian int64. This is the first QCEW material in the local or downstream corpus. It is administrative payroll from the UI tax universe, not survey estimates or corporate filings.

This acceptance follows one repair cycle. The first build kept only counties with at least 1,000 disclosed rows, which dropped 1,529 of 3,143 counties for no protocol reason, and its manifest carried stale probe figures. The repair removed the size filter and replaced every figure with realized numbers.

## Source and rights

- Source: `https://data.bls.gov/cew/data/files/2024/csv/2024_qtrly_by_area.zip`
- Size: 414,158,609 bytes (Last-Modified 2025-09-02)
- Whole-file SHA-256: `d42be9780722c6d2ed68cdce3a8ecf2021cee7efe636c7137cdf7daad2040c10`
- Central directory SHA-256: `eb75fa3d8f2266c64c2c125133b211efa48fe313aef6c0a6014cfc429c321e7e` (650,798 bytes at offset 413,507,789). It pins every member's name, size and CRC32.
- Layout: the BLS NAICS-based quarterly CSV layout (47 columns)
- License: U.S. Government work, public domain. The BLS copyright page says "everything that we publish, both in hard copy and electronically, is in the public domain". The only exceptions are previously copyrighted photos and illustrations and the BLS emblem. It adds "You are free to use our public domain material without specific permission". BLS asks to be cited as the source, and the manifest carries the citation.
- Access: one anonymous resumable curl with a descriptive User-Agent; no credentials.

## Shape and conversion

Each natural record is one county CSV member of the annual zip: every ownership × industry × aggregation-level cell of one county for 2024, with the four quarters adjacent.

Member selection:
- Kept: the 3,143 county-equivalent members, i.e. 5-digit codes not ending in `000` or `999` and not starting with `72` or `78`.
- Excluded: 1,122 MSA/CSA or US aggregates, 81 territory counties, 53 statewide, 51 unknown-county and 1 national member.

Row and value handling:
- Only rows with an empty `disclosure_code` are kept.
- Rows coded `N` (confidentiality suppression, published as 0) and `-` (zero-establishment placeholder) are dropped from both series, so the two series stay row-aligned.
- Wage cells are parsed with `int()` and written unchanged as `array('q')` little-endian, in published row order.
- There is no scaling, reordering or de-interleaving. Lag-4 structure is the native quarterly seasonality of a single column.
- Header, key cells and integer cells are validated strictly; blank wage cells are fatal.

Width: the dollar columns are unbounded integers.
- Total wages are ≥ 2^31 in 4,565 values (0.098%) and ≥ 2^32 in 1,981 values (0.042%, 140 counties).
- Taxable wages are ≥ 2^32 in 173 values (45 counties).
- int32 overflows, so int64 is the smallest native type. This matches the accepted `sec_form13f_infotable_holding_value_usd_i64` profile.

## Accepted output

- County members scanned: 3,143; emitted: 3,143 in each series
- Samples: 3,143 per series, 6,286 in total
- Values: 4,667,628 per series, 9,335,256 in total
- Bytes: 37,341,024 per series, 74,682,048 primary in total
- Values per sample: min 12 (Loving County, TX), p25 600, median 1,025, p75 1,901, max 9,549 (Los Angeles County, CA)
- `total_qtrly_wages_i64`: 0 to 129,688,688,848 (New York County, NY); 31,973 zeros (0.69%)
- `taxable_qtrly_wages_i64`: 0 to 31,570,570,467 (King County, WA); 1,047,279 zeros (22.4%; government cells and quarters past the UI wage base)
- Strict v2: STRONG
  - total: nearest `tr_ood:nih_direct_cost_amt_u64`, fdist 0.257, d_bf 0.146, gap -8.62%
  - taxable: nearest fdist 0.862, gap -14.6%
  - no redundant series, no sibling clones, no fill warnings

## Judge checks

- `gate.py staging/bls_qcew_county_quarterly_wages_i64`: PASS with no warnings (6,286 samples, median 1,025, width 64).
- `bash verify.sh`: passed in 53 s. It re-derives all 6,286 samples byte for byte from the zip, independently of the build module, and checks the emitted set, index fields, constancy, fill, floors and manifest totals.
- The local zip's sha256 equals the pinned value. `build.sh` uses only local files.
- My own `csv.DictReader` parse of 01001 (Autauga), 48301 (Loving) and 36061 (New York) matched both series byte for byte.
- Struct inspection of all samples:
  - no negatives; no duplicate sample files; index min/max match the bytes;
  - bytes 5-7 are always zero;
  - county-total taxable/total medians: Q1 0.48, Q2 0.14, Q3 0.09, Q4 0.07. This confirms the lag-4 advisory is seasonality of one quantity.
  - About 23.6% of aligned 4-blocks repeat their predecessor. This is the published NAICS hierarchy (single-child parents) and was accepted as native table structure.
- Re-derived from the index and matching the manifest and README: 140 and 45 counties with values ≥ 2^32, 31,973 and 1,047,279 zeros, both maxima, and 12 / 1,025 / 9,549 values per sample.
- Rights: I fetched the BLS copyright page and confirmed the public-domain statement and the citation request. No credentials in any script; no personal data.
- Novelty:
  - `novelty.py` crashes on another recipe's malformed URL, so I ran it through a /tmp wrapper that skips unparseable stored URLs.
  - URLs and terms (qcew, quarterly census of employment, qtrly_wages, taxable_qtrly, bls.gov/cew) match only this candidate.
  - `--type`, `--instrument` and `--archive` return 0 families.
