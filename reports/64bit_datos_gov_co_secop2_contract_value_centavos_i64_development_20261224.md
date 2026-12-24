# SECOP II contract value (COP centavos) int64 development

## Outcome

Accepted `datos_gov_co_secop2_contract_value_centavos_i64`: the total awarded value (`valor_del_contrato`) of every public contract signed on Colombia's SECOP II e-procurement platform in 117 closed signing months, 2017-01..2026-11. Values are stored exactly as little-endian int64 Colombian-peso centavos, one sample per signing month.

It is the corpus's first public-procurement family. Other money-amount families already exist at 64 bits (FEC disbursement cents, CVM net-asset centavos, SEC 13F/Form D, IRS 990), so this is new content in a known modality from a new source. Strict v2 measures it as distinct from all of them.

## Source and rights

- Source: datos.gov.co (Socrata) view `jbjy-vk9h`, *SECOP II - Contratos Electrónicos*, published by Agencia Nacional de Contratación Pública - Colombia Compra Eficiente (provenance "official").
- Access: public anonymous SODA `/resource/jbjy-vk9h.csv` endpoint, no app token. The bulk `rows.csv` export returns 410.
- Projection: only `id_contrato`, `fecha_de_firma` and `valor_del_contrato` are requested. Contractor identity, representative, supervisor and bank-account columns are never fetched.
- License: CC BY-SA 4.0. The view metadata gives `licenseId: CC_40_BY_SA`, termsLink `http://creativecommons.org/licenses/by-sa/4.0/legalcode`, and attribution "Agencia Nacional de Contratación Pública - Colombia Compra Eficiente, Bogotá D.C.". `download.sh` re-checks this on every run and fails if it changes.
- Snapshot: the table is live (updated daily). This build is the 2026-12-24 snapshot (`rowsUpdatedAt` 1798108405).
  - Server table: 5,780,459 rows, of which 65,435 have no signing date.
  - Every month was accepted only when the fetched rows equalled the server `count(*)` before and after the pull, with no duplicate `id_contrato`.
  - Drift against the authoring pins was +0 in all 117 months.
  - 328,373,323 CSV bytes; per-month sha256 provenance is stored.

## Shape and conversion

- Natural record: one signing month of contracts, ordered by (`fecha_de_firma`, `id_contrato`). `id_contrato` is globally unique, so the order is total.
- Excluded months:
  - 2015-06..2016-12 (ramp-up)
  - 2017-04 and 2017-06 (fewer than 1,000 contracts each)
  - 2026-12 (not closed)
- Rows with a null `fecha_de_firma` are excluded; their count is logged.
- Conversion: the value token is regex-checked, then `Decimal(token) * 100` must be integral and fit int64, then it is packed `<q`.
- Dropped rows: 17 with non-zero sub-centavo digits and 2 that overflow int64 in centavos (440,120,345,894,223,556 COP and 104,249,364,104,249,364 COP).
- Why centavos: about 98% of values are whole pesos, but 1.93% carry genuine centavo fractions. Exact minor units (the ISO 4217 minor unit for COP) keep every published value bit-exact. This follows the accepted CVM `VL_PATRIM_LIQ` centavos family.
- Only one primary series is emitted. There are no sibling value columns and no auxiliary series.

## Accepted output

- Primary samples: 117 (one per signing month)
- Source rows: 5,678,135
- Primary values: 5,678,116
- Primary bytes: 45,424,928
- Sample size: minimum 1,017 values (2017-01), median 40,861, maximum 487,402 (2026-01)
- Zeros: 41,290 (0.727%)
- Fractional-centavo values kept: 109,826 (1.93%)
- Share of values ≥ 2^31: 46.54%. Share ≥ 2^32: 22.71%. Maximum: 4.015e18 centavos.
- Distinct values: 1,249,769. Most common overall: 12,000,000 COP (55,992 rows).
- Aggregate SHA-256 of the sample bytes (files in sorted order): `9454664b05355dd4adee2cdaafb91e4158b3cbf34a38f541dcc115a3e1a9dc09`
- Strict v2: OK.
  - Best brute-force ratio 3.155 (top op `zl.sparse_num`); production gap -8.33%.
  - Nearest family: `xatu_execution_erc20_usdc_transfer_value_u64` (fdist 0.190, d_bf 0.197, c_top3 0.236, not a clone). All other neighbours are at fdist ≥ 0.37.
  - No fill, sibling or interleave warnings.

## Judge checks

- `gate.py staging/<id>`: PASS with no warnings.
- `verify.sh`: I re-ran it and it passes. Its independent parser matches the bytes, every index field, the provenance sha256s and counts, the manifest totals, and the per-sample degeneracy and upper-32-bit checks.
- Independent bytes check: I re-parsed the raw month CSVs for 2017-01, 2020-01, 2021-05 and 2026-07 with `fractions.Fraction`. The results match the stored `.bin` exactly, and the drops match.
- Distribution checks with `struct` across all 117 samples:
  - no negatives;
  - monthly medians 6.3M–47.8M COP;
  - the most common value in any month is at most 4.5% of its rows;
  - the lowest distinct ratio is 18%;
  - adjacent-equal pairs are 0.6–4%, so there are no concatenation or duplication artifacts;
  - the headline README claims (46%/23% shares, 4.0e18 maximum, 0.73% zeros, 1.93% fractional) are all confirmed.
- License: I opened the downloaded `meta/view.json` myself. CC BY-SA 4.0 is declared for the dataset itself, and CC BY-SA appears in 65 accepted manifests. There are no credentials in any script, and no personal columns are fetched.
- Novelty:
  - `novelty.py --terms` matches only this staging recipe and its ledger row; there is no local, registry or downstream match.
  - `--type/--instrument/--archive` returns 0 for each.
  - `--url` crashes with "Invalid IPv6 URL" on an existing recipe URL (a tooling bug), so I grepped `datasets/*/manifest.toml` and the registry by hand for the datos.gov.co and secop hosts: no match.
  - The FEC, CVM, 13F, IRS 990 and CFPB money families are not among the 10 nearest stored Strict v2 neighbours.
- Precedents in force: `cvm_inf_diario_fund_daily_net_assets_centavos_i64` (exact centavos i64) and `rdw_gekentekende_voertuigen_catalogusprijs_eur_u32` (a live Socrata table taken as a dated snapshot) are both accepted.
- Known limitation: because the source is live, a later re-download may see late additions in past months. `verify.sh` would then flag a mismatch with the manifest totals until the manifest is refreshed.
