# ONS Brazil SIN hourly hydropower reservoir outflow (val_vazaodefluente), uint16

Hourly total outflow (*defluência*: turbined + spilled + other structures, in
m³/s) of every hydropower reservoir of Brazil's National Interconnected System
(SIN), as reported by the generation agents to ONS (Operador Nacional do
Sistema Elétrico) and published in the CKAN dataset
[`dados_hidrologicos_ho`](https://dados.ons.org.br/dataset/dados_hidrologicos_ho)
("Dados Hidráulicos por Reservatório – Base horária").

- **Primary series:** `ons_reservoir_outflow_m3s_u16` holds one homogeneous
  quantity (reservoir outflow, m³/s, integer lattice) stored as little-endian
  uint16.
- **Samples:** one per published monthly file,
  `DADOS_HIDROLOGICOS_HO_YYYY_MM.parquet`, for 2019_01..2026_10 (94 months).
  Each month has about 155–170 reservoirs × about 720 hours, so about 110–126k
  values per sample. A single reservoir-month (~720 values) is below the
  1,000-value median floor. The monthly file is ONS's own distribution unit.
- **Order:** native file order: reservoir-major, `din_instante` ascending
  within each reservoir (every reservoir is one contiguous run; the index
  records `reservoirs` and `reservoir_runs`). Nothing is sorted, resampled or
  de-duplicated.
- **License:** CKAN `license_id` `cc-by` ("Creative Commons Atribuição",
  http://www.opendefinition.org/licenses/cc-by). Attribute ONS.

## Source and pinning

| resource | files | bytes | pin |
|---|---|---|---|
| monthly parquet 2019_01..2026_10 | 94 | 114,470,039 | size + single-part S3 ETag (= MD5), `sources.tsv` |
| monthly CSV 2019_01, 2023_06, 2026_10 (verify only) | 3 | 53,120,262 | size + multipart ETag |
| `DicionarioDados_DadosHidrologicosHorarios.json` | 1 | 1,840 | size + MD5 |
| CKAN `package_show` JSON | 1 | ~0.43 MB | semantic only (license, months listed) |

`discover.sh` (with `scripts/discover.py`) regenerated `sources.tsv` from the
CKAN package and the S3 ListObjectsV2 listing on 2026-12-22. The month list
comes from CKAN's PARQUET resources, not from a hand-typed list.

**Why parquet and not CSV.** Both are serializations of the same table: the
same row count and row order, and verify.sh checks this byte for byte on three
months. Over the scope the CSVs total ~1.5 GB, because every row repeats the
subsystem, basin and reservoir names. The parquet files total 114 MB. The
column is an OPTIONAL DOUBLE with a PLAIN dictionary, snappy-compressed. It is
decoded by `scripts/minipq.py`, the pure-stdlib reader from the accepted
`ons_brazil_geracao_usina_hourly_generation_kw_i32` recipe, extended with
fixed-width physical types (DOUBLE, INT96, ...) and covered by synthetic tests
in `scripts/selftest_minipq.py`.

**Scope choices.**
- 2010_01..2018_12 are also published, but the sampled months are noisier:
  about 0.8% non-integer values in 2010–2011, and 43–57 values above
  65,535 m³/s (e.g. 840,453) in 2013–2014. Skipping them would hide a
  different data-quality regime, so the recipe starts at 2019_01.
- 2026_11 is excluded because its S3 object was regenerated on 2026-12-22.
  ONS keeps rewriting a month file until the end of the following month.
- 2026_12 is the month in progress, regenerated every 15 minutes.

**Revisions.** ONS calls these data "não consistidos" and revises past
months.
- `download.sh` accepts an object whose ETag or size changed since discovery,
  after the full semantic validation, and logs it as `*_revised`. Set
  `ONS_STRICT_PINS=1` to make this fatal.
- Every kept file is re-pinned (bytes, md5, sha256, served ETag) in
  `downloads/<id>/observed_pins.tsv`.
- `build.sh` and `verify.sh` require the local files to match those observed
  pins. `verify.sh` warns about revisions relative to `sources.tsv`.
- A partial download is discarded if the object's ETag changed between runs.

## Conversion

For each monthly parquet:
1. Check the schema: the 18 documented columns, one row group,
   `val_vazaodefluente` DOUBLE, `din_instante` INT96. Every `din_instante`
   must fall within [first day 00:00, next month 00:00]. ONS writes the hour
   *end*: 01:00 covers 00:00–00:59, and the last hour of a day is written
   23:59:00. Those rows are kept.
2. Apply the policy to each `val_vazaodefluente` cell, in row order:
   - null: missing, skipped (`missing_rows`);
   - non-integer: skipped and counted (`nonint_skipped`), never rounded;
   - negative: skipped and counted (`negative_skipped`);
   - greater than 65535: skipped and counted (`over_u16_skipped`);
   - otherwise: `int(v)` written as `<H`.
   Zero is a real value (no release) and is kept.
3. Apply the guards: at least 50,000 values, at least 1,000 distinct values,
   mode share at most 0.5, and violations at most 1% of non-null cells.

On the three probe months, violations were 0–20 per month, out of about
115k values.

Only `val_vazaodefluente` is emitted. Inflow, turbined, spilled, other
structures, transferred flow, levels and useful volume are not emitted.
Turbined flow has stray negative values, and the other columns would be
sibling quantities.

## Verification

`verify.sh` runs the synthetic self-tests, then:
- checks every input's sha256 against `observed_pins.tsv`;
- re-derives every sample from its parquet with a separately written policy
  (`float.is_integer`, struct packing) and byte-compares it, recomputing every
  index counter;
- re-derives the 2019_01, 2023_06 and 2026_10 samples from the official CSVs
  (`csv` module, BOM-tolerant, field-stripped, `Decimal`, decimal comma
  tolerated) without the parquet decoder;
- checks index fields, min/max from the stored uint16, degeneracy guards,
  duplicate samples, and manifest totals. A total mismatch is only a warning
  when inputs were revised upstream.

## Probe statistics (2026-12-22)

| month | rows | kept | missing | nonint | neg | max | distinct | zlib -9 |
|---|---|---|---|---|---|---|---|---|
| 2019_01 | 113,525 | 111,195 | 2,330 | 0 | 0 | 34,776 | 6,819 | 2.38 |
| 2023_06 | 115,864 | 114,307 | 1,537 | 20 | 0 | 22,417 | 6,243 | 2.65 |
| 2026_10 | 126,255 | 126,253 | 0 | 0 | 2 | 26,969 | 8,100 | 2.14 |

About 45–56% of consecutive values repeat exactly. Storage reservoirs hold a
dispatch level for hours; run-of-river plants vary every hour.

An early Strict v2 gate on five probe months (2019_01, 2025_12, 2026_01,
2026_02, 2026_10) gave **STRONG**. The nearest family was
`ons_cpi_local_price_quotes_consumables_pence_u16` at fdist 0.47, and no
neighbour was a clone.

## Realized build (2026-12-22)

94 samples, 10,662,850 uint16 values, 21,325,700 bytes, from 10,778,142 rows
(148–170 reservoirs per month, one contiguous run per reservoir). Skipped:
114,079 null cells, 406 non-integer, 798 negative, and 9 above 65535 (2019_11: 1,
2019_12: 4, 2021_12: 1, 2023_11: 2, 2023_12: 1). The worst month is 2023_11,
with 450 violations out of 106,498 filled cells (0.42%; 403 of them negative),
under the 1% limit. The smallest sample has 98,336 values, and the largest
mode share is 7.3%. Per-sample maxima are 9,032–46,338 m³/s, with 4,655–8,658
distinct values.

The zlsim gate on the full output gave **STRONG** (own ratio 3.41, top op
`zl.delta_int`). The nearest neighbours were `bop_hb_blenderproc_pbr_rendered_depth_u16`
(fdist 0.506), downstream `ctu_uhb_ctg_fhr_u16` (0.507) and
`ons_cpi_local_price_quotes_consumables_pence_u16` (0.521). It flagged no
redundant series and no sibling clones.

## Files

- `download.sh`: CKAN check, pinned resumable curl downloads, semantic
  validation, revision re-pinning.
- `build.sh`: self-tests, then `scripts/ons_build.py`.
- `verify.sh`: self-tests, then `scripts/ons_verify.py`.
- `discover.sh`, `scripts/discover.py`: regenerate `sources.tsv` (not part of
  the download, build and verify path).
- `scripts/minipq.py`: parquet reader. `scripts/ons_hidro.py`: build-side
  helpers. `scripts/validate_download.py`: payload checks.
