# CVM Informe Diário daily fund net assets int64 development

## Outcome

Accepted `cvm_inf_diario_fund_daily_net_assets_centavos_i64`. It collects `VL_PATRIM_LIQ`, the daily net assets (patrimônio líquido) that every registered Brazilian investment fund, fund class or subclass reports to CVM for each business day. The values are stored as exact signed int64 centavos, one sample per frozen monthly Informe Diário file.

This is the first CVM (Brazilian securities regulator) source in the corpus. It is also the first per-fund daily NAV time series. The nearest int64 money families are SEC FSD, 13F, FEC and IRS, and they are unordered cross-sections. This series is grouped by fund, with runs of about 21 business days that change slowly, plus jumps on flow days.

## Source and rights

- Source: CVM Portal Dados Abertos, dataset `fi-doc-inf_diario`, files `https://dados.cvm.gov.br/dados/FI/DOC/INF_DIARIO/DADOS/inf_diario_fi_YYYYMM.zip`.
- Scope: all 60 monthly zips from 2021-01 to 2025-12, 632,334,749 compressed bytes.
  - CKAN notes say months M through M-11 are re-published daily or weekly. In the package record, 2026-01..2026-10 were modified on 2026-12-19, while 2025-12 was last modified on 2026-11-28. So 2025-12 is the newest frozen month.
- Pins:
  - `resources.tsv` records Content-Length, ETag, Last-Modified and the central-directory member name, method, CRC-32 and sizes for each month.
  - `download.sh` records a sha256 per month in `provenance/YYYYMM.json`, and `build.sh` refuses any zip that does not match it.
  - No upstream sha256 is published.
- License: ODbL 1.0. CKAN `package_show` reports `license_id = odc-odbl` and `license_title` "Licença Aberta para Bases de Dados (ODbL) do Open Data Commons", for organization CVM. `download.sh` stops if the license is anything else.
  - The package notes link the `DADOS/` directory, history since 01/2021, as part of the dataset.
  - Attribution to CVM and share-alike are recorded in the manifest.
  - Corpus precedent for ODbL: `geofabrik_osm_densenode_latlon_e7_i32` and the `adsblol` families.
- Safety: fund CNPJs are legal-entity IDs. They are read only to locate rows and are never emitted. There is no personal data.

## Shape and conversion

- Each monthly zip holds one CSV member: latin-1, `;`-separated, CRLF line ends. There are two header layouts:
  - pre-Res.175, 9 columns, 2021-01..2023-11;
  - Res.175, 10 columns with `ID_SUBCLASSE`, from 2023-12.
- `VL_PATRIM_LIQ` is declared numeric(17,2) in the data dictionary, which is checked at download. The column is located by header name.
- Each token must match `-?\d+(\.\d{1,2})?`. It is parsed with Decimal, the exponent is asserted ≥ -2 and exact quantization is asserted, then it is multiplied by 100, bounded by 10^17-1 and packed `<q`.
- Empty, malformed or field-count-mismatched rows are fatal.
- Rows keep published order. Nothing is filtered, deduplicated or reordered, and no sibling columns are emitted.
- Two upstream artifacts are kept as published. The README understates them, so the real numbers are given here:
  - **Res.175 migration double listings.** In 2024-10..2025-08, many migrating funds appear twice for the same (CNPJ, date), once as `FI` and once as `CLASSES - FIF`, and the pairs are adjacent. The worst month is 2025-06: 13,745 extra rows (2.7%), 12,160 of them with identical values. Across all 60 months there are 39,599 extra rows (0.13%). Outside the migration window, repeats are 0–22 per month. The README describes them as "re-filings: 36 of 556,401 rows in 2025-12", which is accurate only for that month.
  - **Subclass interleave.** From 2024-12, funds with several Res.175 subclasses are ordered (CNPJ, date, subclass), so their subclass values alternate by date. They are not one subclass run after another, as the README's "grouped by CNPJ (and subclass)" implies. Subclass rows are 0% through 2024-06, 0.07% in 2024-12 and 1.8% in 2025-12. Alternating transitions are at most about 1.2% of the rows.

## Accepted output

- Primary series: `vl_patrim_liq_centavos_i64` (int64, little-endian, native_numeric)
- Samples: 60, one per month from 2021-01 to 2025-12
- Primary values: 30,425,183
- Primary bytes: 243,401,464
- Sample size: minimum 355,168, median 513,210, maximum 593,746 values
- Values with |v| ≥ 2^32: 15,448,610 overall, 48.7–54.3% per month
- Negatives: 43–493 per month
- Zeros: 939–4,344 per month (the mode, at most about 0.8%)
- Global range: -127,902,875,364,314 to 1,668,176,990,178,562 centavos
  - The extremes are filer outliers within numeric(17,2), kept as published.
  - Typical values run from BRL 1e6 to 1e9.
- Aggregate SHA-256 of the 60 samples concatenated in month order: `b28e9cae1e19ef4eb5207af637987da7958b221a56a84bb2c3e5526467fd3f48`
- Strict v2: OK.
  - Best bruteforce ratio 2.2385 (`zl.sparse_num`), gap -9.65%.
  - Nearest family: `sec_fsd_shares_common_stock_shares_issued_i64` (fdist 0.322, d_bf 0.146, c_top3 0.186).
  - `sec_fsd_usd_assets_i64` matches on d_bf (0.004) and gap, but is apart on fdist (0.395) and c_top3 (0.146).
  - No fill, sibling-clone or interleave warnings.

## Judge checks

- `tools/autocollect/gate.py`: PASS, no warnings.
- Ran `bash verify.sh` myself: exit 0 in about 50 s, 60/60 samples byte-identical to the independent re-derivation (own ZIP/inflate/CRC, integer-string cents parser), with index min/max/sha and manifest totals confirmed. `build.sh` uses only local files and a sha256-gated provenance record.
- Decoded six months (202101, 202306, 202312, 202502, 202508, 202512) with `struct`:
  - Distinct share is 98–99%.
  - 78–84% of consecutive pairs are within 1% (per-fund daily runs).
  - The magnitude histograms are stable, all 100 centavo endings occur, and the int64 width is justified by negatives and the ≥2^32 share.
- Parsed the raw CSVs of every month:
  - Rows are globally CNPJ-sorted, dates never go backwards within a CNPJ, and no date falls outside the file's month.
  - Duplicate-key counts were taken for all 60 months.
  - Subclass interleave was measured in 202106, 202312, 202406, 202412, 202506 and 202512.
  - I characterized the 2025-06 FI/CLASSES-FIF double listing.
- Opened the stored CKAN `package_show`: ODbL, organization CVM, resource list with last-modified dates confirming 2025-12 is frozen. The precedent grep found ODbL in accepted manifests. No credentials in any script.
- Novelty:
  - `novelty.py --url dados.cvm.gov.br` and `--terms cvm inf_diario patrim fundos informe_diario net_asset mutual_fund money_market` found no comparable family locally, in the registry, the ledger or downstream.
  - `--type/--instrument/--archive` found 0 matches.
