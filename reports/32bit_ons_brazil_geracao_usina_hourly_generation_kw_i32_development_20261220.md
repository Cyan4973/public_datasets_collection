# ONS Brazil verified hourly generation per power plant, integer kW int32: development

## Outcome

Accepted `ons_brazil_geracao_usina_hourly_generation_kw_i32` after one repair cycle.

The family is the verified hourly average generation of every individually supervised power plant and plant cluster of Brazil's National Interconnected System (SIN). ONS publishes it as `val_geracao` (MWmed, decimal text on an exact 0.001 MW lattice), and the recipe stores it as exact integer kW.

No ONS or Brazilian grid source existed in the local corpus, the registry or downstream. The nearest families measure different things:
- AEMO dispatch targets and BESS SCADA (f32)
- EIA-930 balancing-authority aggregates (i32)
- Energinet household consumption in Wh (u32)

Strict v2 rates the family OK: nearest fdist 0.38, production gap -8.51%.

The first judge round asked for one change: exclude the individually listed `TIPO III` plants. ONS documents these as unsupervised plants whose data are generation forecasts, and from 2023 the bytes show month-constant fills. The builder implemented the change in the build, the verifier and the self-tests.

## Source and rights

- Source: ONS Dados Abertos, dataset `geracao-usina-2`, "Geração por Usina em Base Horária" (<https://dados.ons.org.br/dataset/geracao-usina-2>).
- Storage: public anonymous S3 bucket `ons-aws-prod-opendata`, prefix `dataset/geracao_usina_2_ho/`.
- Inputs:
  - 48 monthly parquet files `GERACAO_USINA-2_2022_01..2025_12`, 212,988,986 bytes, each pinned by size and MD5 (single-part ETag) in `sources.tsv`
  - the 2025_02 CSV (61,307,068 bytes, multipart ETag), used for cross-checking
  - the JSON data dictionary (1,508 bytes)
  - total download 274,297,562 bytes
- License: CKAN `package_show` (fetched by the judge, 2026-12-20) gives `license_id: cc-by`, `license_title: Creative Commons Atribuição`, `license_url: http://www.opendefinition.org/licenses/cc-by`, author and maintainer ONS. The package's 250 resources include the exact monthly parquet and CSV objects used. ONS states no version; the manifest records SPDX CC-BY-4.0 and says so. Attribute ONS.
- Safety: generation of named power plants; no personal data.

## Shape and conversion

- **Natural record:** one ONS monthly publication file, with `val_geracao` values in source row order: hour-major, then ONS plant order by subsystem, state and plant.
- **Hourly cross-section:** each hour is a cross-section of 475-569 kept plants, covering hydro, thermal, wind, solar and nuclear. The README's "about 500-580" is slightly high; this is a cosmetic difference only.
- **Decoding:** a pure-stdlib parquet reader (`minipq.py` plus `ons_pq.py` for INT96). The file has one row group, snappy compression, data page v1, and dictionary, RLE and PLAIN pages.
- **Conversion:** `kW = Decimal(val_geracao) × 1000`, which must be integral, then little-endian int32.
- **Kept modalities:** TIPO I, TIPO II-A, TIPO II-B, TIPO II-C and Conjunto de Usinas.
- **Excluded rows:**
  - forecast small-plant groups `PQU_*`: 3,448,896 rows
  - forecast `TIPO III` plants: 703,752 rows
  - empty `val_geracao` (whole plant-months not published): 22,282 rows
- **Unknown modality:** any `cod_modalidadeoperacao` outside the 8 observed values is fatal.
- **Off-lattice months:** 2022_05 (23 values), 2023_12 (263) and 2025_09 (27) contain 0.1-kW values. They are excluded whole after an exact re-count; any other off-lattice value is fatal.
- **Excluded by scope:**
  - the yearly 2000-2021 files, a different natural record
  - the 2026 months, the open year that ONS is still revising
- **int32 vs uint32:** no negative value occurs. For non-negative values below 2^31 the int32 and uint32 bytes are identical.

## Accepted output

- Primary samples: 45 (one per monthly file)
- Primary values: 17,496,926
- Primary bytes: 69,987,704
- Minimum / median / maximum sample: 319,464 / 388,632 / 423,336 values
- Value range: 0 .. 10,963,711 kW; 0 negatives
- Zero fraction: 27.0% overall (23.6-32.8% per month)
- Fraction above 65535: 33.1% (28.9-37.1% per month)
- Distinct values per month: 132,170-172,630
- Aggregate SHA-256 of the samples concatenated in index order: `87786c7728b54a62b668c755040c4d48cbf6a9949444dd601e6e8a9c9a05095d`
- Strict v2 (driver):
  - verdict OK
  - best_bf 2.1573, top op `zl.sparse_num`
  - gap_pct -8.51
  - nearest `ngims_l1b_neutral_counts_u32`: fdist 0.38, d_bf 0.52, c_top3 0.62
  - no redundant series, sibling clones, fill warnings or interleave warnings

## Judge checks

- **Gate:** `gate.py` PASS, no warnings.
- **verify.sh:** I ran it myself; it passes (exit 0, 53 s).
  - Self-tests pass, including synthetic TIPO III exclusion (672 rows), unknown modality 'TIPO IV' fatal, and off-lattice month fatal.
  - All 45 samples byte-match the independent re-derivation, and per-month `excluded_tipo3_rows` agree.
  - The 2025_02 CSV re-derivation matches the parquet decode exactly (376,200 values).
  - The 3 off-lattice months are confirmed independently.
- **Local-only builds:** `build.sh`, `ons_build.py` and `ons_verify.py` make no network calls and contain no credentials.
- **Independent decode:** my own script (ons_pq + Decimal) on 2022_01, 2024_06 and 2025_12 produces values identical to the stored `.bin` files.
- **Raw bytes:** I read the samples with `struct` and checked decades, mode, multiples of 10 and 1000, and upper-byte usage.
  - Only about 1% of non-zero values are whole MW, so the kW resolution is genuine.
  - Per-month peaks come from Belo Monte, Itaipu 60 Hz and Tucuruí, all at or under nameplate capacity.
- **Residual fill check across all 45 months:**
  - Plants with one constant non-zero value all month: 0.25% of kept rows.
  - All-zero plant-months: 14.2% of rows, about 90% of them thermal reserve units. These are real zero values; mode_share is 0.33.
- **Rights:** I fetched CKAN `package_show` myself; license and resource membership are as stated above.
- **Novelty:**
  - `novelty.py --url` crashes inside the tool on another recipe's malformed URL ("Invalid IPv6 URL"). I replaced it with a grep for the ONS host and paths across `datasets/`, `staging/` and `attempts/`: no hits outside this candidate.
  - `--terms`: no registry or downstream hits.
  - `--type/--instrument/--archive`: 0 matches each.
- **Strict v2 re-run:** the Energinet sibling was committed after the driver's gate run, so I re-ran `zlsim.py gate`. With Energinet confirmed in the 1,405-family 32-bit library, the result is unchanged: OK, nearest fdist 0.380.
- **Minor cosmetic caveats (non-blocking):**
  - The README's per-hour width "about 500-580 plants" should read about 475-570.
  - The README shape table's header lists 5 probed months but shows 3 rows.
