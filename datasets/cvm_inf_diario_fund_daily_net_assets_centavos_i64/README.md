# CVM Informe Diário: daily fund net assets (VL_PATRIM_LIQ), exact BRL centavos, int64

Every registered Brazilian investment fund (and, since CVM Resolution 175,
every fund class and subclass) reports to the Comissão de Valores Mobiliários
(CVM) a *Informe Diário* for each business day: total portfolio value, quota
price, **net assets (patrimônio líquido)**, subscriptions, redemptions and
number of quota holders. CVM publishes these as one zip per month on its open
data portal. This recipe collects the net-assets column `VL_PATRIM_LIQ`
(`numeric(17,2)` BRL in the data dictionary) of every row as exact signed
centavos in int64.

- Source: <https://dados.cvm.gov.br/dataset/fi-doc-inf_diario>,
  files `https://dados.cvm.gov.br/dados/FI/DOC/INF_DIARIO/DADOS/inf_diario_fi_YYYYMM.zip`
- License: ODbL 1.0 (CKAN `license_id = odc-odbl`; `download.sh` checks it).
  Attribution to CVM and share-alike apply.
- Scope: all **60 frozen months 2021-01..2025-12**, one sample per month.
  Per the CKAN notes, months M..M-11 are re-published daily or weekly. At
  authoring (2026-12-24) that window is 2026-01..2026-12, so it is excluded.
  The annual `HIST/` zips (2000-2020) are not used, which keeps every record
  a single month.
- Download: ~632 MB (60 zips). Uncompressed CSV: ~2.77 GB, streamed and
  never extracted. Realized primary output: 60 samples, 30,425,183 values, 243,401,464 bytes.

## Sample

`samples/<id>/vl_patrim_liq_centavos_i64/inf_diario_fi_YYYYMM.bin` holds the
raw little-endian int64 `VL_PATRIM_LIQ × 100` of every data row of that
month's CSV, in published order. The file is grouped by fund CNPJ (and
subclass), so each fund contributes a run of ~20-23 consecutive business
days. The stream is piecewise smooth (daily mark-to-market) with jumps at
fund boundaries and on flow days, across fund sizes from 0 to ~BRL 264 bn.
In the probes, about half the values exceed 2^32 centavos, ~0.3% are zero and
~0.02-0.1% are negative (funds with negative equity). Zeros and negatives are
kept as published.

Not emitted: `VL_TOTAL`, `CAPTC_DIA` and `RESG_DIA` (sibling money columns
from the same file), `VL_QUOTA` (quota price) and `NR_COTST` (count proxy),
along with identifiers and dates.

## Schema

| months | header |
|---|---|
| 2021-01..2023-11 | `TP_FUNDO;CNPJ_FUNDO;DT_COMPTC;VL_TOTAL;VL_QUOTA;VL_PATRIM_LIQ;CAPTC_DIA;RESG_DIA;NR_COTST` |
| 2023-12..2025-12 | `TP_FUNDO_CLASSE;CNPJ_FUNDO_CLASSE;ID_SUBCLASSE;DT_COMPTC;VL_TOTAL;VL_QUOTA;VL_PATRIM_LIQ;CAPTC_DIA;RESG_DIA;NR_COTST` |

The column is located by header name. The meaning and declared type of
`VL_PATRIM_LIQ` did not change with the rename. Files are latin-1,
`;`-separated, with CRLF line ends.

## Conversion and policy

Every token must match `-?\d+(\.\d{1,2})?`. It is parsed with
`decimal.Decimal`, the exponent is asserted `>= -2`, the value is quantized to
0.01 (exactness asserted), scaled by 100 to an exact int, bounded by
`numeric(17,2)` (|v| ≤ 10^17−1), and packed as `<q`. Any empty cell, blank
or malformed line, field-count mismatch or bad token is **fatal**. Nothing is
replaced by 0 or dropped. Subclass rows and the rare repeated
(fund, subclass, date) keys (re-filings: 36 of 556,401 rows in 2025-12) are
kept in published order.

## Scripts

- `discover.sh` documents how `resources.tsv` was pinned: a HEAD request plus
  a 1 KiB suffix range for each month, giving size, ETag, Last-Modified and
  the ZIP central directory (member name, CRC-32, sizes). It is not part of
  the pipeline.
- `download.sh` runs a self-test and checks the license and data dictionary.
  For each month it compares the HEAD size with the pin (fatal if it differs;
  an ETag change only warns), downloads with resumable curl, then runs
  `scripts/cvm.py validate-zip`: pinned central directory, full inflate with
  CRC, known header, and every row parsed. It then writes
  `downloads/<id>/provenance/YYYYMM.json` with the sha256.
- `build.sh` runs `scripts/cvm.py build` from local files. It repeats the
  checks, requires the provenance sha256, and writes the samples, the index
  `index/<id>/samples.jsonl` (with month, schema, source sha256, min, max,
  negatives, zeros, `abs_ge_2_32`, distinct count) and
  `filtered/<id>/ingest_stats.json`.
- `verify.sh` runs `scripts/cvm_verify.py`, an independent path: its own ZIP
  parse, raw inflate with CRC check and an integer-string cents parser with
  no Decimal. It re-derives every sample byte for byte, checks the index, and
  rejects any sample with fewer than 100k values, distinct values under 50% of
  rows, one value filling more than 10%, or fewer than 10% of values with
  |v| ≥ 2^32. It also checks the manifest totals.

## Notes

- Nearest corpus families are the int64 money cross-sections:
  `sec_form13f_infotable_holding_value_usd_i64`,
  `sec_fsd_2015q1_2024q4_numeric_values_i64`,
  `fec_oppexp_committee_disbursement_amount_cents_i64` and
  `irs_soi_eo_extract990_total_revenue_assets_usd_i64`. Those are unordered
  amounts. This one is a per-entity daily time series with strong serial
  correlation inside each fund run. This is the first CVM (Brazilian
  regulator) source in the corpus.
- Strict v2 (`tools/autocollect/strict_v2.py gate`, 2026-12-24): verdict OK,
  not redundant. Nearest by features is `sec_fsd_shares_common_stock_shares_issued_i64`
  (fdist 0.322, d_bf 0.146, c_top3 0.186). `sec_fsd_usd_assets_i64` has
  nearly the same best bruteforce ratio (d_bf 0.004; 2.248 vs 2.239) and
  production gap (-9.64% vs -9.65%), but it is clearly apart on features
  (fdist 0.395) and on top-3 operation ratios (c_top3 0.146). Mode share is 0.5%;
  there are no fill or interleave warnings.
- Extreme values are kept as published, for example 202502 max 5.23e15
  centavos and 202508 max 1.67e16 (both within numeric(17,2), likely filer
  entry errors), and 202505 min -1.11e14.
