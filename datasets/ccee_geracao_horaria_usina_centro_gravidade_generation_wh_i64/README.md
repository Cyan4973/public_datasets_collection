# CCEE geracao_horaria_usina: hourly plant-parcel generation at the centre of gravity (exact Wh, int64)

**Source.** CCEE (Câmara de Comercialização de Energia Elétrica, Brazil), Portal de
Dados Abertos, dataset
[`geracao_horaria_usina`](https://dadosabertos.ccee.org.br/dataset/geracao_horaria_usina)
(organization Infomercado). The dataset has one gzip CSV per reference month. At
authoring (2026-12-25) it lists 32 months, 202403..202610.

**License.** CC BY 4.0. The CKAN record
(`package_show?id=geracao_horaria_usina`) declares `license_id = "CC-BY-4.0"`,
`license_title = "Creative Commons Attribution 4.0"` and
`license_url = "https://creativecommons.org/licenses/by/4.0/"`. `download.sh`
re-checks this on every run and fails if it changes. The general ccee.org.br
site terms (non-profit reproduction with attribution) cover site content. The
dataset-level CC BY 4.0 grant covers these data objects. Attribution: CCEE,
dataset `geracao_horaria_usina`, monthly resources 202403..202610, extracted
2026-12.

**Material.** `GERACAO_CENTRO_GRAVIDADE` is the energy each plant parcel
generated in one hourly settlement period. It is SCDE-metered generation,
adjusted by the internal-loss and loss-sharing factors to the settlement centre
of gravity. It is published in MWh with up to 6 decimals, trailing zeros
stripped (`320.33756`), so the source lattice is exactly 1 Wh. Each value is
converted exactly to integer Wh and stored as signed int64:

- negatives occur (rare small net auxiliary consumption), so unsigned is impossible;
- the largest hydro parcels exceed 2^32 Wh (maximum realized: 10,607,552,463 Wh),
  so int32 is impossible.

Rows are in published order: settlement hour 001..N, and within each hour
about 3,000-4,100 parcels of every technology (wind, solar, small and large
hydro, biomass, gas, oil, coal, nuclear). Realized per month: 24.0-34.7% exact zeros (mostly solar at night), 1-36
negatives (433 in total, minimum -7,675 Wh), 181-1,560 values above 2^32 Wh
(maximum 10,607,552,463 Wh), no blank cells.

**Scope.** All 32 published months. One sample per monthly file, kept whole
(2.25-3.08 M values, 18-25 MB per sample). Realized total: 84,502,944 values,
676,023,552 bytes.

**Only one column is emitted.** The loss factors, the sparse dispatch and
restriction columns, ONS verified generation and the physical-guarantee
columns are not emitted.

## Files

- `resources.tsv`: pinned month, CKAN resource name, resource id, URL at
  authoring and exact byte size (from one-byte range GETs, 2026-12-25).
  Upstream publishes no checksum. `download.sh` records each file's sha256 in
  `downloads/<id>/provenance/<YYYYMM>.json`, and `build.sh` requires it to match.
- `download.sh`:
  1. fetches `package_show` and checks the license;
  2. resolves each month's current `pda-download.ccee.org.br/<token>/content` URL
     by resource name, since the tokens may rotate;
  3. checks the served size against the pin;
  4. downloads resumably (`curl -C -` into `.part`);
  5. validates the file: full gunzip with CRC, header contains
     `GERACAO_CENTRO_GRAVIDADE`, first row belongs to the month.
- `build.sh` / `scripts/ccee.py`: parses with `csv.reader`. `SIGLA_USINA` can be a
  quoted field with an embedded newline, so a plain line split is wrong. Every
  record must have 36 fields and the file's `MES_REFERENCIA`. Each value goes
  through `Decimal(text) * 10**6`, which must be integral, and the output is
  written as `array('q')` in little-endian order.
- `verify.sh` / `scripts/ccee_verify.py`: re-derives every sample independently
  (raw zlib inflate, its own quote-aware record scanner, an integer-string Wh
  parser without Decimal) and compares bytes. It also checks the index, the
  degeneracy limits (fill <= 80%, >= 50,000 distinct values, >= 1 M values),
  that every sample has at least one |v| >= 2^31, and the manifest totals.

## Missing values

Blank cells are dropped and counted per month. More than 1% blank cells in a
month is fatal. None were seen in probes. Malformed tokens, field-count errors
and month mismatches are fatal. Zeros and negatives are kept.

## Caveats

- If CCEE re-publishes a month (re-settlement), its size changes and
  `download.sh` fails with a "re-pin" message rather than silently mixing
  versions.
- The measurement type is the same as `ercot_mis_60d_sced_smne_gen_resource_mwh_f64`
  (settlement-metered generation), but this is a different market (Brazil,
  hydro-dominated, hourly), and here the values sit on an exact integer Wh
  lattice rather than in float64.
