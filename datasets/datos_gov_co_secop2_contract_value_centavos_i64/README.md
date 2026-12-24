# Colombia SECOP II contract value (exact COP centavos, int64)

`valor_del_contrato` is the total awarded value of every public contract
signed on Colombia's SECOP II e-procurement platform. This recipe stores it
exactly as signed int64 centavos, with one sample per signing month: 117
months, 2017-01..2026-11. Rows are ordered by `(fecha_de_firma, id_contrato)`.

- Source: datos.gov.co (Socrata) view `jbjy-vk9h`, *SECOP II - Contratos
  Electrónicos*, published by Agencia Nacional de Contratación Pública -
  Colombia Compra Eficiente.
- License: CC BY-SA 4.0. The view metadata
  (`https://www.datos.gov.co/api/views/jbjy-vk9h.json`) declares
  `"licenseId": "CC_40_BY_SA"`, with `termsLink`
  `http://creativecommons.org/licenses/by-sa/4.0/legalcode` and attribution
  "Agencia Nacional de Contratación Pública - Colombia Compra Eficiente,
  Bogotá D.C.". `download.sh` re-checks this on every run and fails if it
  changes.
- Output: `samples/<id>/valor_del_contrato_centavos_i64/secop2_YYYYMM.bin`
  (little-endian int64), plus `index/<id>/samples.jsonl`.

## Scope and exclusions

At authoring (2026-12-24) the table had 5,780,459 rows, and `id_contrato` was
unique (count = count distinct).

| excluded | rows | why |
|---|---|---|
| `fecha_de_firma` null | 65,435 | no signing month |
| 2015-06..2016-12 | 1,350 | ramp-up months, each < 1,000 contracts |
| 2017-04, 2017-06 | 912, 799 | < 1,000 contracts |
| 2026-12 | 33,828 | month not closed |

That leaves 117 months and 5,678,135 rows. The month list and the authoring
counts are pinned in `resources.tsv`. They came from
`$select=date_trunc_ym(fecha_de_firma) AS m, count(*) AS n&$group=m`, and
`download.sh` re-runs and logs that query.

Inside the kept months the builder drops two kinds of rows, and counts each
month's drops in the index and in `filtered/<id>/ingest_stats.json`:

- 17 rows have non-zero sub-centavo digits, e.g. `9899999.982`. There are 18 in
  the whole table.
- 2 rows overflow int64 in centavos: 440,120,345,894,223,556 COP and
  104,249,364,104,249,364 COP.

All other values are kept, including about 0.73% exact zeros (41,290 in the 2026-12-24 snapshot) (zero-value
framework agreements) and large outliers that fit int64 (max about 4.0e18
centavos).

Monthly counts are uneven, and the pattern is real. It is consistent with (not verified against) Colombia's *Ley de Garantías*
restricting direct contracting for about four months before elections:
January surges and February-June are thin in national election years (2018,
2022, 2026: 2026-01 has 487k contracts, 2026-03 has 17k). Year-start batches
of service contracts also inflate January in other years.

## Why centavos

About 98% of values are whole pesos. About 1.9% (109,826 kept rows in the 2026-12-24 snapshot) carry 1-2 decimal
digits, typically instalment-derived amounts such as `6462933.33`. Storing
whole pesos would have to round or drop those rows. Storing floats would turn
an exact decimal lattice into binary approximations. Exact integer centavos
keep every published value bit-exact, so most stored values are multiples of
100. This follows the accepted CVM `VL_PATRIM_LIQ` centavos family. About 46%
of values exceed 2^31 centavos and about 23% exceed 2^32, so int64 is the
narrowest native width.

## Live source and snapshot semantics

The view is updated daily (`rowsUpdatedAt` changes) and the bulk
`rows.csv?accessType=DOWNLOAD` export returns 410. So `download.sh` captures a
dated snapshot through the SODA `/resource/jbjy-vk9h.csv` endpoint, with
source-side projection to `id_contrato,fecha_de_firma,valor_del_contrato`. No
contractor or entity identity fields are requested. For each month it:

1. queries the server `count(*)` (before);
2. fetches 50,000-row offset pages with `$order=fecha_de_firma,id_contrato`.
   This is a total order because `id_contrato` is unique;
3. queries `count(*)` again (after);
4. accepts the month only if fetched == before == after, no `id_contrato`
   repeats, every timestamp is inside the month and non-decreasing, and every
   value token is a plain decimal. On count drift it re-fetches, up to 3
   attempts. HTTP 4xx and malformed payloads are fatal;
5. writes `months/secop2_YYYYMM.csv` and `provenance/YYYY-MM.json`. The JSON
   holds the server count, fetched rows, the authoring pin, sha256, bytes,
   `x-soda2-truth-last-modified` and the exact query.

`build.sh` and `verify.sh` read only these local files and refuse a CSV whose
sha256 differs from its provenance. Late additions upstream mean a re-run can
see slightly different counts than the pins. Drift is logged, not fatal. The
manifest `sample_count`/`total_size_bytes` describe the built snapshot.

## Conversion

`build.sh` (`scripts/secop.py build`) does the following:

1. Parse with the `csv` module.
2. Check the value token against the regex `-?digits(.digits)?`.
3. Compute `Decimal(token) * 100`. If the result is not integral, drop the row
   as sub-centavo. If it falls outside the int64 range, drop it as overflow.
4. Pack with `array('q')`, little-endian.

`verify.sh` (`scripts/secop_verify.py`) independently re-parses the raw bytes,
using a quoted-field splitter and an integer-string centavos parser (no csv,
no Decimal). It then:

- compares the sample bytes and every index field;
- re-checks provenance;
- rejects samples with < 1,000 values, distinct values < 5%, or a single value
  above 50%;
- requires >= 10% of all values with |v| >= 2^32;
- requires drops <= 0.1%;
- checks the manifest totals.

## Novelty and nearest families

This is a new source: there is no other datos.gov.co or public-procurement
family. The nearest int64 money families are FEC disbursement cents, CVM fund
NAV centavos and SEC Form D offering amounts. An early Strict v2 gate on six
probe months (2018-08, 2019-06, 2021-06, 2023-04, 2025-10, 2026-08) returned
**OK**:

- The nearest neighbour was `xatu_execution_erc20_usdc_transfer_value_u64`
  (fdist 0.18, d_bf 0.16, not a clone).
- `sec_formd_offering_amount_sold_usd_i64` was at fdist 0.43.
- The production gap was -9.1%, with no fill warning (mode share 2%).

Only `valor_del_contrato` is emitted. The sibling value columns
(`valor_pagado`, `valor_facturado`, ...) and the signing timestamps are
deliberately not emitted.
