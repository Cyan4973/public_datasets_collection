# Etalab geo-DVF residential built floor area uint16 development

## Outcome

Accepted `etalab_geodvf_residential_built_surface_m2_u16` from the pinned Etalab geo-DVF delivery `2025-12` (the DGFiP April 2026 release, data through 2025-12-31).

This is the first real-estate floor-area family in the corpus. The closest existing quantity is `hmlr_ppd_residential_sale_price_gbp_u32`, which is a sale price (32-bit, United Kingdom). That is a different quantity, country and width. The downstream le-u16 pool has only categorical `acs_pums_house_*` codes.

## Source and rights

- Source: `https://files.data.gouv.fr/geo-dvf/2025-12/csv/<YEAR>/departements/<DEP>.csv.gz`. The host 302-redirects to the public OVH S3 bucket `geo-dvf`.
- Files: 485 (years 2021–2025 × 97 départements). DVF does not cover 57/67/68 (Alsace-Moselle) or 976 (Mayotte).
- Compressed bytes: 537,765,716. Every file is pinned by size and MD5 (S3 ETag) in `sources.tsv`, and SHA-256 is recorded at download time.
- Licence: Licence Ouverte / Open Licence v2.0 (`lov2`, SPDX `etalab-2.0`).
  - Geo-DVF data.gouv.fr record: id `5cc1b94a634f4165e96436c1`, organisation data.gouv.fr. `download.sh` asserts this licence and keeps the record.
  - Upstream DGFiP record: id `5c4ae55a634f4117716d5656`, Ministères économiques et financiers.
- DGFiP reuse conditions: no indirect re-identification (LPF art. R112 A-3) and no search-engine indexing. The recipe writes only the floor-area column. The index holds only year, département, counts, source URL and MD5.
- Durability: data.gouv.fr now lists this per-geography tree as "[ARCHIVE] … suppression au 31/11/2026". Older dated deliveries are already gone; only `2025-12/` and `latest/` remain. The files were fully served on 2026-12-22. If they are removed, `download.sh` fails loudly, and the recipe must be re-pinned to the national annual files of a later delivery. The accepted TAIFEX recipe is the precedent for a rolling source.

## Shape and conversion

- One sample per published département × year file. The file is a table, and the sample is one filtered column of it, in native row order.
- Rows kept: `type_local` in {Appartement, Maison}, cross-checked against `code_type_local` 1/2. Outbuildings (no surface) and commercial premises (a different regime reaching tens of thousands of m²) are excluded.
- Each `surface_reelle_bati` is an integer string, packed unchanged as `<H`. There is no scaling, clamping, dedup, sorting or concatenation.
- Missing values: an empty surface is dropped and counted. Per year 2021–2025 the counts are 83, 158, 285, 104 and 97, at most 0.025% of residential rows. More than 1% in a year is fatal.
- Fatal checks:
  - a decimal, zero or overflow surface
  - a malformed row
  - a foreign `code_departement`
  - a date outside the file's year
  - a mismatch between type and code
- Repeats: 727,973 consecutive repeats (11.7%) are native DVF rows. One house repeats once per land-culture line, and equal-size lots appear within a mutation. They are documented and kept.

## Accepted output

- Primary series: `residential_built_surface_m2_u16`, uint16, little-endian.
- Samples: 485 (97 per year).
- Values: 6,234,465 (2021: 1,523,245; 2022: 1,440,236; 2023: 1,125,293; 2024: 1,012,854; 2025: 1,132,837).
- Bytes: 12,468,930.
- Sample size: minimum 1,281 values, median 10,307, maximum 55,747.
- Value range: 1–3,160 m². Global quantiles: p1 15, p50 75, p99 238, p99.9 391. There are 811 distinct values.
- Values above 255: 42,984 (0.69%), present in every sample.
- Strict v2: OK.
  - Best compression ratio (best_bf) 2.16, top operation `zl.range_pack`; gap -3.62%.
  - Nearest family: `local:medrxiv_details:medrxiv_details_title_length`, at fdist 0.1569, d_bf 1.4%, c_top3 2.0%, gap -7.32. It is not a clone.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `gate.py` passed with no warnings.
- **Verify:** I ran `bash verify.sh` myself and it passed: 485 samples, 6,234,465 values, 53 s.
- **Local-only build:** I confirmed `build.sh` and `verify_geodvf.py` read only `.data/downloads` and contain no credentials.
- **Bytes:** I re-derived 2023/75, 2025/2A, 2022/974 and 2024/59 with my own `csv.DictReader` parse and got exactly the same bytes. I checked little-endian byte order from the raw bytes.
- **Extremes:** the 3,160 m² maximum is a 20-room Maison sold in Paris, which is plausible. The sub-9 m² values are Paris apartments.
- **Repeats:** I classified them in two source files.
  - In 01/2021, 973 of 1,383 are the same house on different `nature_culture` lines.
  - In 75/2024, they are mostly distinct lots of equal size.
  - Both patterns come from the source; the recipe adds no repeats.
- **Index statistics:** every sample has a maximum of at least 256. Distinct values per sample range from 163 to 395.
- **Licence:** I opened the stored API record (`lov2`) and fetched the upstream DGFiP record myself (`lov2`, with the R112 A-3 conditions).
- **Durability:** a listing of `files.data.gouv.fr/geo-dvf/` showed only `2025-12/` and `latest/`. A one-byte range GET on a pinned file returned 206.
- **Novelty:** `novelty.py --terms`, `--type`, `--instrument` and `--archive` all came back clean. The vocabulary's nearest entry is a different quantity. The downstream le-u16 pool has only categorical ACS PUMS housing codes. `novelty.py --url` crashes on a URL-parsing bug in the tool that this recipe does not cause, so I grepped the layers directly for the source paths instead.
