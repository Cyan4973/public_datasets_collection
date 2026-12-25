# CCEE geracao_horaria_usina centre-of-gravity generation (Wh) int64: development

## Outcome

Accepted `ccee_geracao_horaria_usina_centro_gravidade_generation_wh_i64` from the
CCEE (Câmara de Comercialização de Energia Elétrica, Brazil) open-data portal.

The family is new content in a known modality.
- The local corpus already holds plant-level hourly generation: `ons_brazil_geracao_usina_hourly_generation_kw_i32` (the ONS operator's verified generation, integer kW) and `nz_emi_unit_level_generation_kwh_u32`.
- At 64-bit it holds settlement-metered generation as float64 in `ercot_mis_60d_sced_smne_gen_resource_mwh_f64`.

This recipe differs in several ways:
- the publisher is the settlement chamber;
- the values are SCDE revenue-meter generation adjusted by the internal-loss and loss-sharing factors;
- it covers about 3,000–4,100 parcels per hour, including small CGH/PCH hydro and solar;
- the values sit on an exact 1 Wh lattice, so int64 is the narrowest exact width.

On the bytes it is STRONG under Strict v2.

## Source and rights

- Source: CKAN dataset `geracao_horaria_usina` (organization Infomercado, maintainer CCEE-GAIM), https://dadosabertos.ccee.org.br/dataset/geracao_horaria_usina
- Resources: 32 monthly GZIP CSVs, `geracao_horaria_usina_202403` .. `_202610`, served from `pda-download.ccee.org.br/<token>/content`. URLs are resolved by resource name at download time.
- Pinned compressed bytes: 1,754,505,106 in total, with per-file sizes in `resources.tsv`. Upstream publishes no checksums, so the sha256 of each file is recorded at download and enforced by `build.sh`.
- License: CC BY 4.0. `package_show` declares `license_id = CC-BY-4.0` and `license_url = https://creativecommons.org/licenses/by/4.0/`. Its "Termo Legal" extra applies CC BY 4.0 to the portal's "conteúdos, dados e bases de dados" and allows distribution, modification and adaptation with attribution.
- The ccee.org.br site Terms of Use limit reproduction to non-profit use only for "conteúdo público do site" and never mention open data. The dataset-level grant governs these files.
- `download.sh` fails if the license changes.

## Shape and conversion

Each natural record is one reference-month file: a ';'-separated CSV with 36 columns, one row per plant parcel per hourly settlement period. Rows are hour-major, and parcel order within each hour is as published. For example, 202510 holds 744 periods × 3,731 parcels.

Only `GERACAO_CENTRO_GRAVIDADE` is emitted. The text is MWh with at most 6 decimals, and each value is converted exactly to integer Wh. The build path checks each token with a regex, multiplies `Decimal` by 10^6 and asserts integrality, then writes the result as little-endian int64.

Loss factors, dispatch and restriction columns, ONS-verified generation and physical-guarantee columns are not emitted. Blank cells would be dropped and counted, with more than 1% blanks fatal; none occur.

## Accepted output

- Primary samples: 32 (every published month)
- Primary values: 84,502,944
- Primary bytes: 676,023,552
- Minimum sample: 2,245,680 values
- Median sample: 2,619,504 values
- Maximum sample: 3,081,648 values
- Zeros: 24.0–34.7% per month; blanks: 0
- Negatives: 433 in total, 1–36 per month, minimum −7,675 Wh (wind-farm auxiliary consumption)
- Values ≥ 2^32: 181–1,560 per month; maximum 10,607,552,463 Wh
- Distinct values: 1.34–1.83 M per month
- Strict v2: STRONG. Nearest is `fec_oppexp_committee_disbursement_amount_cents_i64` (fdist 0.6998, d_bf 0.11, c_top3 0.24). gap_pct −11.96%, best_bf 3.60 (zl.sparse_num). No redundant, sibling, fill or interleave flags.

## Judge checks

- `gate.py` passed with no warnings.
- I ran `verify.sh` myself and it exited 0. Its independent decoder (raw zlib inflate, its own quote-aware record scanner, integer-string Wh parser) reproduced all 32 samples byte-for-byte and matched index min/max and the manifest totals.
- `build.sh` uses only local files, guarded by sha256 against the provenance records.
- I inspected 202403, 202510, 202610 and 202603 with `array('q')`.
  - Quantiles, bit-length histograms (reaching 33–34 bits) and top-value shares are plausible.
  - Only about 1.5% of positive values are whole kWh, so the Wh lattice is really used.
  - The first rows of 202510, the last rows of 202603 and its first negatives match the raw CSV text.
- Builder claims about zeros, negatives, values ≥ 2^32 and blanks were confirmed against the build log for all 32 months.
- License: I read the saved and live `package_show` and the site Terms of Use myself. The scripts contain no credentials. The rows describe power plants only.
- Novelty:
  - `novelty.py --terms` found no CCEE matches. `--url` crashed in the tool's URL normalization, so I grepped manifests for `ccee.org` instead and found none.
  - `--type` lists only ERCOT SMNE f64.
  - The vocabulary shows the ONS Brazil i32 and NZ EMI u32 plant-generation families.
  - Labelled `new_content_same_modality`.
