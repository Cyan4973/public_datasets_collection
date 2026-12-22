# Tracking the Sun PV system DC capacity float64 development

## Outcome

Accepted `oedi_tts_pv_system_size_dc_kw_f64`. It holds the rated DC capacity in kW (`pv_system_size_dc`) of every US distributed solar PV system with a positive value in Berkeley Lab's Tracking the Sun 2024 release, as published on the Open Energy Data Initiative data lake. There is one native little-endian float64 sample per published state partition file.

**Relation to the existing corpus:**
- The nearest family by quantity is `mastr_einheiten_solar_bruttoleistung_w_u32`: German Marktstammdatenregister PV unit gross capacity, stored as integer watts at 32-bit.
- This recipe has a different source, country, representation and width. That makes it a new source for a quantity already present at 32 bits; it is not a new modality.
- By source shape (per-entity Parquet DOUBLE column), the nearest accepted family is `nyc_tlc_yellow_taxi_meter_fare_distance_f64`. Its Parquet reader is reused here with the logic unchanged.

## Source and rights

**Source:** `s3://oedi-data-lake/tracking-the-sun/2024/state=XX/part-NNNNN-975d0624-ef42-4442-a6b6-46e6cbd8f20b.c000.snappy.parquet`
- 27 files, 118,055,123 bytes in total, written by Spark 3.5.0 / parquet-mr 1.13.1, LastModified 2025-02-28.
- Each file has one row group.
- Each file is pinned in `resources.tsv` by key, size, ETag (CA's is a 10-part multipart ETag), footer length and footer SHA-256.

**License:** CC BY 4.0. The evidence is on OEDI submission 3 (<https://data.openei.org/submissions/3>):
- The JSON-LD reads `"license": "https://creativecommons.org/licenses/by/4.0/"`.
- The page-header License badge links to CC BY 4.0.
- The AWS Open Data Registry entry `oedi-data-lake.yaml` licenses the bucket under "Creative Commons Attribution 3.0 United States License" and lists `arn:aws:s3:::oedi-data-lake/tracking-the-sun/`.
- `download.sh` fetches both pages and validates these statements by content.

**Personal data:** only the capacity column is fetched. Zip code, city, installer, system IDs and dates are neither downloaded nor emitted.

## Shape and conversion

**Natural record:** one published state partition file (27 states: AR AZ CA CO CT DC DE FL IL MA MD ME MN NH NJ NM NY OH OR PA RI TX UT VA VT WA WI). Values are kept in stored row order. Older releases (2018-2023) are excluded, so each system appears once.

**Download:** `download.sh` range-fetches only each file's footer and its `pv_system_size_dc` column chunk:
- 483,836 footer bytes plus 6,903,364 chunk bytes, i.e. 7,387,200 bytes in total.
- Every range response must match the pinned ETag and Content-Range object size.
- Each state is decoded and checked against the footer `null_count`, `min`, `max` and `num_rows` before it is marked complete.

**Decoding:** `scripts/ttspq.py` matches the accepted `tlcpq.py` reader line-for-line after the docstring. It handles the Thrift compact footer, pure-Python snappy, the PLAIN dictionary page and v1 PLAIN_DICTIONARY pages, with CRC32 on all 214 pages. The real data has 27 dictionary pages and 187 v1 dictionary data pages, and no PLAIN-fallback or v2 pages.

**Values and missing data:**
- Values are copied bit-exactly; there is no scaling or remap.
- Rows with the Tracking the Sun missing code -1 are dropped: 33,953 rows in total, at most 6.7% per state (RI). There are no nulls and no other non-positive values.
- The index records `null_count`, `sentinel_minus1_count` and `other_nonpositive_count` for each state.

**Width:** float64 is the native width. Only 4.8%-26% of values per state are float32-exact.

**Value structure:**
- Many values are module count × module STC rating, such as 9.28116 or 12.16782, and they recur thousands of times.
- Round sizes such as 4.2, 6.0 and 7.2 are also common.
- CA includes LBNL CEC-AC→DC conversions with about 15 significant digits.

**Outliers:** implausible upstream values are kept as published: AZ max 1,078,569 kW, OR 466,200 kW, UT 424,000 kW, CA min 0.00218 kW. They match the footer statistics and are not a fixed missing-value code.

## Accepted output

| Quantity | Value |
|---|---|
| Source rows | 3,426,466 |
| Rows dropped (−1 code) | 33,953 |
| Primary samples | 27 |
| Primary values | 3,392,513 |
| Primary bytes | 27,140,104 |
| Smallest sample | 116 values (AR) |
| Median sample | 16,938 values (WI) |
| Largest sample | 1,895,800 values (CA, about 56%) |
| Per-state median capacity | 5.12 to 9.145 kW |
| Values above 1 MW (all states) | 5,771 |
| Global min / max | 0.00217691776088459 / 1,078,569.0 kW |
| Aggregate SHA-256 (samples concatenated AR..WI) | `e28260c9e3dad5dab1a3f7ca92b4afd30e784a44373cffaf7e5da7485f2eb162` |

**Strict v2 (driver):** verdict OK.
- best_bf 5.542, top op `zl.tokenize_numeric_sorted`, gap_pct −2.4.
- Nearest family is `pubchem_cid_monoisotopic_mass_f64` (fdist 0.2097, d_bf 47%).
- No redundant-series, sibling-clone, fill or interleave flags.

## Judge checks

- **Mechanics:** `gate.py` passes with no warnings.
- **Reproducibility:** `verify.sh` passes in 3 s. It re-decodes all states, re-filters on an independent `struct.iter_unpack` path, and checks byte equality, index fields, drop accounting, floors and manifest totals.
- **Local build:** `build.sh` uses only local downloads, gated by the `.complete` stamps. The scripts contain no network calls and no credentials.
- **Independent decode:** I wrote my own stdlib Thrift-compact/snappy/RLE-hybrid decoder under `/tmp/autocollect/`. It reproduces AR, RI, OH, WA, DC, TX, AZ, MN and CA byte-for-byte (CA SHA-256 identical over 1,895,800 values). The only non-positive value is −1.0.
- **Footer schema:** `pv_system_size_dc` is physical type 5, optional, among 80 columns. The Spark row metadata says `double`.
- **Bytes:** inspected 7 states with struct.
  - Distributions are plausible and rows are unsorted.
  - Top-value share is at most 15.3% (WA 12.0).
  - Distinct counts run from 88 (AR) to 71,991 (CA), and all 27 sample hashes are distinct.
- **License:** confirmed by reading the downloaded submission HTML (JSON-LD and badge) and the registry YAML (License line and tracking-the-sun ARN).
- **Novelty:**
  - `novelty.py --url` crashed on a malformed URL in an existing recipe ("Invalid IPv6 URL"), so I re-ran its logic with a wrapper that tolerates unparseable URLs.
  - Results: same host only (other OEDI prefixes), and no term matches in recipes, registry, ledger or downstream.
  - `--type generation_unit_installed_capacity` matches only the 32-bit MaStR family.
- **Minor documentation imprecision (non-blocking):** the README and manifest `representation_notes` state 10-16% float32-exact, while the realized range is 4.8%-26%. The builder summary has the correct range.
