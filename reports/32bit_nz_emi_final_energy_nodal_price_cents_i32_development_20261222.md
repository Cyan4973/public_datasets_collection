# NZ EMI final nodal energy price (cents) int32 development

## Outcome

Accepted `nz_emi_final_energy_nodal_price_cents_i32`. The family holds the official final nodal (locational marginal) wholesale electricity prices at every New Zealand grid point of connection, for every half-hour trading period. They come from the Electricity Authority EMI `DispatchAndPricing/FinalEnergyPrices` monthly files and are stored exactly as signed integer cents.

This is the first nodal cleared-price family in the corpus. The nearest families are:
- `aemo_nem_dispatch_regional_rrp_f64`: regional cleared price, 5 series, 64-bit float.
- `omie_mibel_dayahead_offer_curve_price_centi_i32` and `elexon_bmrs_bod_ccgt_offer_price_pence_i32`: 32-bit offer and bid prices, not cleared prices.
- `nz_emi_metered_reactive_power_net_kvarh_i32`: the same blob container but a different data object.

## Source and rights

- Source: anonymous Azure container `emidatasets.blob.core.windows.net/publicdata`, files `Datasets/Wholesale/DispatchAndPricing/FinalEnergyPrices/ByMonth/YYYYMM_FinalEnergyPrices.csv`.
- Pinned files: 120 (199701, 199704, ..., 202607, 202610). `sources.tsv` pins Content-Length and ETag for each, plus Content-MD5 for the 4 files whose listing carries one (202101/04/07/10).
- Download bytes: 1,210,750,784.
- License: CC BY 4.0.
  - The EMI LegalInformation page (https://www.emi.ea.govt.nz/LegalInformation) licenses copyright material on emi.ea.govt.nz and its API platform under CC BY 4.0.
  - The Authority's site-wide statement (https://www.ea.govt.nz/copyright-disclaimer-transparency/) says the same.
  - The exclusions (trademarks, tools and models, third-party works, s46 "Restricted Information", MOSP agreements) do not cover market price data.
  - The basis is the same as for the accepted `nz_emi_metered_reactive_power_net_kvarh_i32`.
- Recent ByMonth files are regenerated on the 5th of the following month, after prices are declared final (the next business day under real-time pricing).

## Shape and conversion

- One sample is one published monthly CSV. Only `DollarsPerMegawattHour` is emitted. `TradingDate`, `TradingPeriod` and `PointOfConnection` are used only for validation and ordering.
- Prices are 2-decimal $/MWh. Cents are computed with exact string arithmetic and written as little-endian int32 in published order: date, then period, then the file's POC order, which is alphabetical and stable within each file.
- 116 files are fixed 2-decimal with LF line endings. The four 2021 re-exports are CRLF with trailing zeros stripped. They carry the same 0.01 tick: every text is enforced canonical, and the share of values that are multiples of 10c (about 10.5%) matches the fixed-2 months.
- Validation, which is fatal on failure: exact header, every calendar day present, DST-aware period counts (46/48/50), (date, period) order, unique POCs, at least 100 POCs per period. Nothing is clipped or imputed.
- The ±100,000 $/MWh early-market penalty prices and the rare negative prices are kept as published.

## Accepted output

- Primary samples: 120
- Primary values: 43,239,879
- Primary bytes: 172,959,516
- Minimum sample: 306,720 values (200004)
- Median sample: 360,096 values
- Maximum sample: 384,288 values (201401)
- Value range: -10,000,000 .. 10,000,000 cents
- Outside int16: 2.11% (912,513 values, of which 45,231 are ±10,000,000 penalty prices). Above uint16: 0.249%.
- Negative values: 1,083
- Largest single-value share in any sample: 0.3195 (202601, value 1 cent, a hydro-spill month). No fill warnings.
- Strict v2: OK. Nearest family `tr_ood:ncbi_assembly_protein_coding_gene_count_u32` at fdist 0.2046 (d_bf 0.198, c_top3 0.264). Best bf 3.31 via `zl.range_pack`, gap -3.29%.

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh`, run by me: VERIFY OK, 120 of 120 months.
  - The verifier is independent of build: line splitting, `decimal.Decimal`, and zoneinfo DST.
  - Built samples are byte-equal to its re-derivation.
  - Source SHA-256 is cross-checked against both `download_plan.tsv` and the index.
- Bytes, decoded with `struct`:
  - 7 months (199701, 200107, 201001, 201610, 202101, 202407, 202601): 2,000 random rows each matched `Decimal(text)*100` with 0 mismatches.
  - The value count equals the CSV row count, and POC order is consistent and sorted.
  - Price levels are plausible: $26/MWh in 1997, $220/MWh in 2024-07, 1¢ spill runs in 2026-01.
  - Each period holds about 220 distinct prices across about 241 nodes.
  - The structure is unchanged across the Nov 2022 switch to real-time pricing, so the series is one quantity, unit and tick.
- Width: signed values are needed. 100 of 120 months exceed int16, and the upper bytes carry real prices of $327-$10,000/MWh as well as the published penalty values. Not hollow.
- Rights: I opened the EMI LegalInformation page and the EA copyright statement myself. No credentials in any script; no personal data.
- Novelty: `novelty.py` (`--url`, `--terms`, `--type/--instrument/--archive`, `--vocabulary`) finds no nodal or cleared electricity price family at 32-bit, locally or downstream.
  - Labelled `new_content_same_modality`, because cleared electricity prices exist at 64-bit (AEMO RRP).
- Minor notes, not blocking:
  - The manifest cites the ea.govt.nz statement; the EMI LegalInformation page is a more specific citation for the same grant.
  - The builder's "1,384,090,752 downloaded bytes" includes an earlier fetch attempt. The pinned and realized download is 1,210,750,784 bytes.
