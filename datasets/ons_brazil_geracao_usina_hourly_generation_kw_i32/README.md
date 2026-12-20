# ONS Brazil verified hourly generation per power plant, integer kW (int32)

Source: ONS (Operador Nacional do Sistema Elétrico) Dados Abertos,
dataset **Geração por Usina em Base Horária** (`geracao-usina-2`),
<https://dados.ons.org.br/dataset/geracao-usina-2>, served from the public
anonymous S3 bucket `ons-aws-prod-opendata`, prefix
`dataset/geracao_usina_2_ho/`.

License: CC BY. CKAN `package_show?id=geracao-usina-2` (2026-12-20):
`license_id: cc-by`, `license_title: Creative Commons Atribuição`,
`license_url: http://www.opendefinition.org/licenses/cc-by`, author ONS.
Attribute ONS.

## What is collected

ONS describes the dataset as "Geração verificada de usinas, conjuntos de usinas
e grupos de pequenas usinas em base horária" (verified hourly generation of
plants, plant clusters and groups of small plants). Each monthly table has one
row per (hour, plant) with 12 columns: `din_instante`, subsystem, state,
`cod_modalidadeoperacao`, `nom_tipousina`, fuel, plant name, `id_ons`, `ceg`,
and `val_geracao` (MWmed, i.e. the hour's average MW).

- **Natural record**: one monthly publication file `GERACAO_USINA-2_YYYY_MM`,
  2022_01..2025_12 (48 files, 45 used: see the off-lattice exclusion under
  Conversion). ONS publishes 2000..2021 as yearly files, a
  different natural record, which are excluded. The 2026 months are excluded
  as the current, still-open publication year: on 2026-12-20, 2026_11 had been
  re-published the same day and 2026_12 was partial.
- **Series**: `ons_geracao_usina_hourly_kw_i32`, one int32 sample per month,
  values in **source row order**. Rows are hour-major: each hour is a
  cross-section of about 500-580 plants in ONS order (subsystem, state,
  plant), covering hydro, thermal (gas, coal, oil, biomass), wind, solar and
  nuclear.
- **Kept modalities**: `cod_modalidadeoperacao` in `TIPO I`, `TIPO II-A`,
  `TIPO II-B`, `TIPO II-C` and `Conjunto de Usinas`. These are the plants and
  plant clusters ONS supervises.
- **Excluded rows**, two kinds with the same cause. The ONS package notes say
  the dataset includes "usinas Tipo III, que não possuem relacionamento com o
  ONS, e os dados são referentes a previsões de geração": plants that ONS does
  not supervise, whose values are generation forecasts rather than verified
  generation, so they come from a different generation process.
  - The small-plant aggregate groups: `Pequenas Usinas (Tipo III)` and
    `Pequenas Usinas (MMGD)` (ids `PQU_*`, about 117 groups such as
    `PQU ALPEAL HID - CARGA GLOBAL` or `PQU ACRAC FOTOV MMGD`). 3,448,896
    rows, counted in the index as `excluded_group_rows`.
  - The 17-22 individually listed `TIPO III` plants per month. Their ids
    share no prefix, so they are excluded by modality. The bytes confirm
    these are forecast fills: in 2022_01 they vary hourly, but from 2023 on
    each plant carries one constant value for the whole month (Angélica
    62.940 MW x 720, Bocaiúva 10.713 MW x 720), and in 2025_12 all 17 are
    zero. 703,752 rows, counted in the index as `excluded_tipo3_rows`.

  The build checks that modality and the `PQU_` prefix agree, and it fails on
  any `cod_modalidadeoperacao` outside the eight observed values (the five
  kept ones, `TIPO III` and the two `Pequenas Usinas` groups).
- **Missing values**: null or empty `val_geracao` strings are dropped. These
  are whole plant-months that ONS did not publish (e.g. 2 plants x 720 h in
  2024_06). Zeros are real values and are kept.

## Conversion

`val_geracao` is a UTF-8 string column in the parquet, e.g. `185.99600000`.
Zero is written `0E-8`. Values have 8 fractional digits whose last 5 are
almost always zero, so the data sit on an exact 0.001 MW = 1 kW grid. The build
computes `Decimal(text) * 1000` and requires the result to be an integer (an
off-lattice value is fatal, not rounded).

**Off-lattice months excluded.** A scan of all 48 files at build time found
313 of about 19.4 M non-group values with a 4th decimal (0.1 kW resolution), in
three months only:

| month   | off-lattice values | where |
|---------|-------------------:|-------|
| 2022_05 | 23  | two wind Conjuntos (Serra do Mato, Serrote A), all ending in 5 |
| 2023_12 | 263 | about 2 hours across ~140 hydro plants (Itaipu 60 Hz, Tucuruí, ...) |
| 2025_09 | 27  | wind Conjuntos Global I/II, Potiguar, all ending in 5 |

Rather than round those values or switch the whole series to 0.1 kW units
(which would make 99.998% of values multiples of 10), these three months are
excluded whole, as the screener notes asked. They are declared in
`OFF_LATTICE_MONTHS` in both `ons_build.py` and `ons_verify.py`. The build
re-counts exactly the declared number of off-lattice values before it skips a
month. A listed month found on-lattice, or any off-lattice value in another
month, is fatal. verify.sh confirms the three months independently with its
own parser and checks they have no index row. They are still downloaded
(about 13 MB) so this check can run. The build also requires |kW| <= 20,000,000
(20 GW, above Itaipu's 14 GW), then writes little-endian int32 via
`array('i')`.

int32 rather than uint32: generation is a signed net quantity and the parser
accepts signs. A scan of all 48 months found no negative value (so u32 would
also fit); the realized count (0) is in `filtered/<id>/build_summary.json` and the index
(`negative_count`). Non-negative values below 2^31 have identical bytes either
way.

## Shape of the data (probed months 2022_01, 2022_02, 2023_10, 2024_06, 2025_12)

| month   | rows    | kept    | PQU groups excl. | TIPO III excl. | empty | zeros  | > 65535 kW | max kW     |
|---------|---------|---------|------------------|----------------|-------|--------|------------|------------|
| 2022_01 | 429,384 | 354,240 | 59,520           | 15,624         | 0     | 94,972 | 113,072    | 10,931,207 |
| 2024_06 | 500,136 | 400,056 | 84,240           | 15,120         | 720   | 103,328| 134,906    | 8,142,037  |
| 2025_12 | 485,496 | 385,056 | 87,048           | 12,648         | 744   | 96,069 | 135,870    | 8,570,470  |

About **27% of values are zero** (24-33% per month: offline units, night-time
solar, calm wind, peaking thermal plants in reserve). About **33% exceed
65535 kW**, so the upper bytes are used; the rest is a heavy-tailed spread
from 1 kW to about 11 GW (the largest single plants). Each month has about
132k-173k distinct values.

**Realized scope** (build 2026-12-20): 45 samples, 17,496,926 values,
69,987,704 bytes; zero fraction 27.0%, fraction above 65535 kW 33.1%, 0
negatives, min 0, max 10,963,711 kW. Rows excluded: 3,448,896 PQU group rows
and 703,752 TIPO III rows. Empty values dropped: 22,282. Per-month counts are in the index and in
`filtered/<id>/build_summary.json`.

## Novelty and nearest families

There is no other Brazilian / ONS source in the corpus. The nearest local
families are:

- `eia930_ba_hourly_balance_mw_i32`: U.S. balancing-authority aggregates,
  integer MW, one BA time series per sample, no zeros.
- `epa_campd_hourly_unit_gross_load_mw_u16`: U.S. fossil units, u16 MW.
- `aemo_nem_dispatchload_unit_totalcleared_mw_f32`: dispatch targets, f32.

The distinct regime here is a zero-heavy, multi-technology plant
cross-section per hour, at kW resolution on an exact integer lattice, with
hydro dominant. A sibling candidate,
`energinet_eds_private_consumption_heating_hourly_wh_u32` (Danish consumption
in Wh), measures a different quantity. Byte-level similarity is left to the
Strict v2 gate.

## Files

- `sources.tsv`: the 48 monthly keys with size, MD5 (= single-part S3 ETag)
  and Last-Modified, pinned at authoring.
- `s3_listing_20261220.tsv`: the full ListObjectsV2 key list (249 keys) at
  authoring time.
- `download.sh`: fetches the data dictionary JSON, the 48 parquets (including
  the 3 excluded months, used only by the exclusion check) and the
  2025_02 CSV, 274,297,562 bytes in total, with resumable curl. It checks size
  and MD5/ETag against the pins, and `scripts/validate_download.py` checks
  each file semantically: schema, the hours of the month, parseable values.
  ONS states the data may be revised after publication. A changed object is a
  hard error unless `ONS_ACCEPT_REVISED=1` is set, in which case it is
  accepted after the same semantic validation and its hashes are logged.
- `build.sh` runs the synthetic self-tests, then `scripts/ons_build.py`.
  Outputs:
  `samples/<id>/ons_geracao_usina_hourly_kw_i32/GERACAO_USINA-2_YYYY_MM.bin`,
  `index/<id>/samples.jsonl`, `filtered/<id>/build_summary.json`.
- `verify.sh` runs the self-tests, then `scripts/ons_verify.py`. It
  re-derives every sample through a separate path: minipq column access, a
  hand-written decimal parser, and exclusion by `PQU_` prefix or `TIPO III`
  modality (the TIPO III count is checked against the index). It
  byte-compares each sample, re-derives 2025_02 from the official CSV, and
  checks index fields, sha256 uniqueness, degeneracy guards (>= 1,000
  distinct values, no value > 80%) and the manifest totals.
- `scripts/minipq.py` and `scripts/selftest_minipq.py`: pure-stdlib Parquet
  BYTE_ARRAY reader (snappy, Thrift compact, dictionary / RLE_DICTIONARY /
  PLAIN pages), copied from the accepted
  `hf_coilstellaration_coilset_field_error_curvature_f64` recipe.
  `scripts/ons_pq.py` adds INT96 timestamps and the ONS schema checks.
  `scripts/selftest_ons.py` writes a synthetic file in the ONS layout and
  checks the build and verify decoders against known values.

## Caveats

- ONS revises data ("processo de consistência recorrente"). The pins reflect
  the objects as of 2026-12-20.
- Row order inside an hour follows ONS's plant ordering. Plants that are
  commissioned or retired change the per-hour cross-section width
  (429k rows in 2022_01, 500k in 2024_06).
- The forecast-based small-plant groups and TIPO III plants are excluded by
  design. Including them would mix a modelled quantity into a metered one.
