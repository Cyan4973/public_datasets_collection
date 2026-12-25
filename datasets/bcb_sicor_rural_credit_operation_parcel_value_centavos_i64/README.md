# BCB SICOR rural credit: contracted value per operation item (VL_PARC_CREDITO), int64 centavos

Every rural-credit operation item registered in Brazil's SICOR (Sistema de
Operacoes do Credito Rural e do Proagro, Banco Central do Brasil) since
2013-01-01, as published in the raw microdata files
`SICOR_OPERACAO_BASICA_ESTADO_YYYY.gz`. The one primary series is
`VL_PARC_CREDITO`, the credit amount contracted for one item, converted
exactly to signed int64 centavos. There is one sample per emission month
(`DT_EMISSAO`), 2013-01..2026-11, which gives 167 samples.

## Source and pinning

- Page: https://www.bcb.gov.br/estabilidadefinanceira/tabelas-credito-rural-proagro
  (JSON: `api/paginasite/sitebcb/estabilidadefinanceira/tabelas-credito-rural-proagro`),
  section "2. Sicor - Microdados do Credito Rural e do Proagro (desde 01/01/2013)",
  "Operacoes contratadas (Recursos Publicos e Privados)".
- Files: `https://www.bcb.gov.br/htms/sicor/DadosBrutos/SICOR_OPERACAO_BASICA_ESTADO_{2013..2026}.gz`.
  There are 14 files with 788,299,205 bytes in total, which decompress to
  about 5.41 GB. The decompressed text is streamed and never written to disk.
- BCB regenerates every file on Wednesdays and Sundays. All 14 files carry
  Last-Modified `Wed, 23 Dec 2026 12:14 GMT`. `resources.tsv` pins the
  following for each file:
  - Content-Length, Last-Modified and ETag
  - the published `.hash`. During authoring this was confirmed to be the
    sha256 of the **decompressed** payload, using
    `SICOR_GLEBAS_WKT_2013.{gz,hash}`.
  - the gzip trailer CRC-32 and ISIZE
- `download.sh` stops with an error when the size, the Last-Modified or the
  `.hash` drifts. It never accepts drift silently. To re-pin, run
  `bash discover.sh > resources.tsv` (metadata requests only), then rebuild
  and update the manifest totals.
- The sha256 of each `.gz` is recorded at download time in
  `downloads/<id>/provenance/<year>.json`. `build.sh` requires it to match.

## Rights

The licence is ODbL 1.0. The chain of evidence is as follows; it is recorded
in the manifest and checked by `download.sh`:

1. `https://dadosabertos.bcb.gov.br/api/3/action/package_show?id=matrizdadoscreditorural`
   ("Matriz de Dados do Credito Rural - MDCR") has `license_id: odc-odbl` and
   the notes "Base de dados de origem: Sistema de Operacoes do Credito Rural e
   do Proagro (SICOR)". The DadosBrutos files are the raw SICOR (microdata)
   layer behind the MDCR. The MDCR package's own resources are the aggregated
   Olinda API.
2. The BCB Plano de Dados Abertos (https://www.bcb.gov.br/acessoinformacao/dadosabertos)
   says BCB open data are "disponibilizados sob licenca aberta que permita sua
   livre utilizacao, consumo ou cruzamento".
3. All 148 BCB CKAN packages that match "credito rural" are `odc-odbl`, so
   ODbL is the portal-wide licence.

There is one gap: the DadosBrutos directory and the page itself carry no
licence text of their own.

Obligations: credit Banco Central do Brasil / SICOR. ODbL share-alike applies
to any adapted database that is used publicly.

There is no personal data. The rows identify the lending institution
(`CNPJ_IF`) and carry codes. They hold no identifier for the borrower.

## Conversion

The file is decoded as latin-1, LF line ends, `;`-separated. The header must
equal the pinned 47-column line that starts with `#REF_BACEN` and ends with
`PC_BONUS_CAR`. `DT_EMISSAO` is column index 3 and `VL_PARC_CREDITO` is index
27.

Each value must match `^-?\d{1,17}(\.\d{1,2})?$`. It is converted with
`int(reais)*100 + int(cents.ljust(2,'0'))` with the sign applied. No float is
ever used.

Rows are not strictly date-sorted inside a year file (26 inversions in the
first 176k rows of 2013), so each file gets a full streaming pass and its rows
are bucketed by `DT_EMISSAO` month. Years are processed in ascending order and
each year's buckets are appended to `YYYY-MM.bin`. A row whose `DT_EMISSAO`
lies in another year's month therefore lands in that month, after the
month's own-year rows. The index records `source_year_counts` for each
sample, and the build log reports the `dt_other_year` count.

Items (`NU_ORDEM`) of one contract (`REF_BACEN`) stay as separate values,
which gives one value per published row.

Missing-value policy, applied identically in download validation, build and
verify:

- An empty value drops the row. The drop is counted and becomes fatal above
  1% of a file. Realized: 0 of 30,363,773 rows were empty.
- Zeros and negatives are kept and counted. Realized: 111 zeros (all in
  2013-2017) and 0 negatives.
- Rows dated 2026-12 (the month still open at pinning) are excluded and
  counted.
- Rows dated outside 2013-01..2026-12 are excluded, counted, and fatal above
  1% of a file.
- Any other malformed field is fatal.

Only `VL_PARC_CREDITO` is emitted. The sibling `VL_*` columns are different
quantities, and `VL_RECEITA_BRUTA_ESPERADA` would add clone risk.

## Verification

`verify.sh` does not import `sicor.py`. It runs its own raw-zlib multi-member
inflate, looks columns up by header name, and uses its own date and
integer-centavos parsers (it strips the dot and scales by the number of
fractional digits). It then:

- re-derives every month and compares the bytes
- re-checks the decompressed sha256 and the CRC pins
- checks the index fields and statistics
- rejects samples with fewer than 1,000 values, fewer than 100 distinct
  values, or one value filling 80% or more
- requires at least one |v| >= 2^32 so that int64 is justified
- requires manifest `sample_count` and `total_size_bytes` to match the output

The parser's self-test covers a synthetic two-member gzip with cross-year,
empty, zero and digest-mismatch cases. During authoring, a full synthetic
14-year run of validate, build and verify passed, and a one-byte tamper was
detected.

## Realized scope (build of 2026-12-25)

- 167 monthly samples, 2013-01..2026-11, holding 30,363,773 operation items
  and 242,910,184 bytes of int64.
- Items per month range from 21,237 (2016-04) to 323,159 (2014-08).
  2016-03..2016-06 hold only 21-45k items with high minima, so small-ticket
  operations seem to be missing from the published 2016 file for those
  months. They are kept as published.
- Exclusions: none in practice. 0 empty values, 0 rows dated 2026-12 (the
  pinned 2026 file ends in 2026-11), 0 rows outside the window, and 0 rows
  in another year's file. 111 zeros (2013-2017) and 0 negatives are kept.
- Values run from 0 to 300,000,000,000 centavos (R$3 billion). 2,815 values
  are at or above 2^32 (at least 1 in every month except 2013-01 and
  2016-03). There are 5,392,325 distinct values; 69.6% are whole reais and
  37.5% are multiples of R$1,000. The most common values are R$5,000
  (4.8%), R$6,000 (3.3%) and R$4,000 (3.0%). The dominant Pronaf ticket
  changes by year (R$2,500 in 2013, R$6,000 in 2023-01..06, R$3,000 and
  then R$10,000 in 2025-2026), and it fills 2-29% of a month.
- Nearest families to check under Strict v2: `datos_gov_co_secop2_contract_value_centavos_i64`,
  `fec_oppexp_committee_disbursement_amount_cents_i64`,
  `usaspending_usda_assistance_federal_action_obligation_cents_i64`,
  `cvm_inf_diario_fund_daily_net_assets_centavos_i64` and SEC Form D.
- Strict v2 (`zlsim.py gate`, 2026-12-25): verdict OK, not redundant, no
  sibling or interleave warnings. best_bf 4.168 (`zl.range_pack`), mode
  share 0.22. The nearest neighbour is
  `sec_formd_offering_amount_sold_usd_i64:formd_total_offering_amount_usd_i64`
  (fdist 0.250, d_bf 0.106, not a clone). Next come BLS QCEW quarterly wages
  (0.376), the SEC FSD principal amount (0.376) and Form D amount sold
  (0.398). SECOP, FEC, USAspending-USDA and CVM do not appear among the 8
  nearest neighbours.
