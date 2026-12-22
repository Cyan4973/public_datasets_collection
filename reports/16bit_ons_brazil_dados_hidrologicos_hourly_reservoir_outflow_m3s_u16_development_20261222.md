# ONS Brazil hourly reservoir outflow uint16: development report

## Outcome

Accepted `ons_brazil_dados_hidrologicos_hourly_reservoir_outflow_m3s_u16`, built from the ONS Dados Abertos dataset `dados_hidrologicos_ho` ("Dados Hidráulicos por Reservatório – Base horária").

This family is separate from the accepted `ons_brazil_geracao_usina_hourly_generation_kw_i32`:

| | that recipe | this recipe |
|---|---|---|
| ONS dataset | `geracao_usina_2_ho` | `dados_hidrologicos_ho` |
| quantity | electrical generation | hydraulic release |
| field | `val_geracao` | `val_vazaodefluente` |
| unit and width | kW, i32 | m³/s, u16 |

This recipe preserves the hourly total outflow (*defluência*: turbined + spilled + other structures) of every SIN hydropower reservoir, as reported by the generation agents. It is a dispatch-driven operational quantity: storage reservoirs hold piecewise-constant levels and run-of-river plants vary hourly.

## Source and rights

- **Source:** public anonymous S3 bucket `ons-aws-prod-opendata`, prefix `dataset/dados_hidrologicos_ho/`, linked from the ONS CKAN portal.
- **Monthly parquet files:** 94 files, `DADOS_HIDROLOGICOS_HO_2019_01..2026_10.parquet`, 114,470,039 bytes. Each is pinned by size and single-part ETag (= MD5) in `sources.tsv` and re-pinned by sha256 in `observed_pins.tsv`.
- **Verify-only CSV serializations:** 3 files (2019_01, 2023_06, 2026_10), 53,120,262 bytes.
- **Data dictionary:** JSON, 1,840 bytes. It declares `val_vazaodefluente` = "Vazão da defluencia, em m3/s".
- **License:**
  - CKAN `package_show` gives `license_id` `cc-by` ("Creative Commons Atribuição", author ONS). `download.sh` re-checks this on every run.
  - It is mapped to SPDX CC-BY-4.0. That is an assumption, because the portal gives no version; it is the same mapping as the accepted ONS generation recipe.
  - Attribution to ONS is required.
- **Revisions:** ONS labels the data "não consistidos" and may revise them.
  - `download.sh` accepts and logs revised objects after the full semantic validation. `ONS_STRICT_PINS=1` makes a revision fatal.
  - This run had 0 revisions.

## Shape and conversion

- **Natural record:** one ONS monthly publication file.
  - Values are kept in native row order: reservoir-major, then hour-ascending.
  - Each reservoir forms one contiguous run of 720–744 hours.
  - A single reservoir-month is below the 1,000-value floor, and a reservoir's series continues across files. This follows the accepted ONS generation precedent.
- **Decoder:** the pure-stdlib parquet reader (`minipq`), extended from the accepted ONS recipe to handle DOUBLE and INT96, with synthetic self-tests.
- **Value policy:**
  - null cells are missing and skipped;
  - non-integer, negative and >65,535 values are skipped and counted, never rounded;
  - everything else is written exactly as little-endian uint16.
- **Scope:**
  - 2010–2018 are excluded because sampled years have off-lattice values and values above 65,535.
  - 2026_11 and 2026_12 are excluded because ONS is still rewriting them.
  - Only one column is emitted.

## Accepted output

| | |
|---|---|
| Source rows | 10,778,142 |
| Reservoirs per month | 148–170 |
| Skipped: null | 114,079 |
| Skipped: non-integer | 406 |
| Skipped: negative | 798 |
| Skipped: >65,535 | 9 |
| Worst month | 2023_11, 0.42% violations |
| Primary samples | 94 (one per monthly file) |
| Primary values | 10,662,850 |
| Primary bytes | 21,325,700 |
| Minimum sample | 98,336 values |
| Median sample | 113,327 values |
| Maximum sample | 126,253 values |
| Per-sample maxima | 9,032–46,338 m³/s |
| Distinct values per sample | 4,655–8,658 |
| Largest mode share | 7.3% |

- Aggregate SHA-256 of the samples concatenated in index order: `b930043753637c84d9d3c586e562f14dd5d5e4498338111dc9c6bfe91910cdf0`
- Strict v2: **STRONG**. best_bf 3.41, top op `zl.delta_int`, gap_pct 1.09. The nearest family is `bop_hb_blenderproc_pbr_rendered_depth_u16` at fdist 0.506. There are no redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **verify.sh:** I re-ran it; it exits 0.
  - All 98 input sha256 values match.
  - All 94 samples are re-derived byte-identically through a separate float policy.
  - The 2019_01, 2023_06 and 2026_10 CSV re-derivations (Decimal, no parquet decoder) are identical.
  - Index counters, min/max and manifest totals are consistent.
- **Writer coverage:** the CSV cross-check covers parquet writers 5.0.0, 19.0.0 and 20.0.0, but 7 months use 1.5.1-SNAPSHOT or 17.0.0.
  - I range-probed the 2024_01 and 2024_10 CSVs: the first and last 600 KB, plus three 800 KB mid-file chunks of 2024_01 containing 27 null cells.
  - Every chunk matches the stored sample exactly, at monotonically increasing positions.
- **Bytes:** struct decode of 13 samples.
  - Integer m³/s from 0 to about 46k, with a physically plausible seasonal pattern.
  - Zeros 3–7%, H0 9.4–10.6 bits, 43–60% consecutive repeats, about 45% of values above 255. The width is honest.
- **Full scan of all 94 months:**
  - Series duplicated between reservoirs are 0.16% of values (three pairs that the source reports identically).
  - Constant reservoir-months are 1.07% of values.
  - The fictitious-reservoir type is 0.01% of values.
  - Rare single-hour reporting spikes are genuine unvalidated source values.
- **Rights:** I read the downloaded CKAN JSON myself and confirmed cc-by on this exact package. No credentials appear in any script, and the data contain no personal information.
- **Novelty:** I ran `novelty.py` through a /tmp wrapper, because the tool crashes on an unrelated exomol URL template.
  - URL, term, type, instrument and archive checks found no prior family.
  - The only same-host recipe is the ONS generation recipe (different dataset, field, unit and width).
  - The only discharge relatives are f32 natural river flow families, so the label is `new_quantity`.
