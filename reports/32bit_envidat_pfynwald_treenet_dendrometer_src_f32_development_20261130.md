# EnviDat Pfynwald VPDrought point-dendrometer stem radius change float32 development

## Outcome

Accepted `envidat_pfynwald_treenet_dendrometer_src_f32`. It holds continuous 10-minute stem radius change (SRC) series from high-precision Natkon point dendrometers. The sensors are mounted at 1.5 m on *Pinus sylvestris* stems in the WSL Pfynwald VPDrought experiment (Valais, Switzerland). The data comes from the TreeNet database at the LM level, the highest level after automatic and manual corrections.

This is a new quantity for the corpus: a sub-daily stem water-status and growth signal. The accepted sibling `envidat_pfynwald_vpdrought_sapflux_density_f32` comes from the same experiment but is a different EnviDat package (DOI 10.16904/envidat.750) with a different sensor (Implexx heat-ratio sap flow) and a different quantity (cm3 cm-2 h-1). The ITRDB tree-ring-width family is annual u16 ring widths, not a continuous dendrometer signal.

## Source and rights

- Source: EnviDat CKAN package `pfynwald-vpdrought-experiment-stem-radius-change-treenet` (id `571cf7ad-edda-4e1f-9e9d-45014c39a9e2`), DOI 10.16904/envidat.751
- Resources:
  - `pfynwald_vpdrought_dendrometer_2024.zip`: 61,781,663 B, S3 ETag MD5 `32e57eed22fff5996b1a7e3f6ec1dfb0`, sha256 `9f666ee9a66d8ce5e5e83818276461e4169888254c14ba0b8d63dd0bf828e833`
  - `pfynwald_vpdrought_dendrometer_2025.zip`: 62,493,309 B, S3 ETag MD5 `9c30c26afc40eeff1b77124622f00c85`, sha256 `4090ce603a00e51b66377992b0618ee77cf0a19cbf06c6564dd1e931ada20a61`
- License: CC BY 4.0. package_show gives `license_id = cc-by`, "Creative Commons Attribution (CC-BY 4.0)", https://creativecommons.org/licenses/by/4.0/. Both resources have restricted level `public`. download.sh re-checks the license, DOI and resource sizes on every run.
- Citation: Zweifel, R.; Wilhelm, M.; Hummel, D.; et al. (2026), EnviDat, doi:10.16904/envidat.751.

## Shape and conversion

Each zip contains three members:

- `10Minutes_<year>.txt`: CSV with columns `messvar_id,variable,aggregation,messtime,messval,unit,valtype,quality_flag`, about 665 MB uncompressed.
- A metadata txt that maps `messvar_id` to variable, tree, treatment, installation and sensor.
- A daily file, which is not used.

The 10-minute member is streamed with `zipfile` and never extracted. Only messvars whose `varname_name` is exactly `Stem dendrometer signal, point automatic` are kept: 73 in 2024 and 72 in 2025, all with variable_id 269, unit µm and height 1.5 m. The derived tree water deficit (TWD) and accumulated growth (GRO) messvars are excluded.

Each natural record is one messvar in one yearly file, i.e. one tree-year. Rows are sorted by messtime, and duplicate or off-lattice timestamps are fatal. The decimal `messval` is rounded once to IEEE float32 and written little-endian.

Missing values and corrections:

- NA rows are dropped and counted. All 852 are 2025-12-31 22:00–23:50, 12 in each of the 71 2025 series that run to year end.
- Provider gap-fill rows (38,399) and QC-corrected rows (52,702) are kept and counted per sample.
- Tree-years with fewer than 1,008 values are skipped. Only 2024 messvar 10778, with 11 values, is affected.

Print precision follows the installation group, which the index field `installation_name` identifies:

- 92 `PFY_SC*` scaffold samples (48 trees) use a 0.001 µm grid.
- 52 `PFY_TN_*` TreeNet-plot samples (26 trees) use 6 decimals, and some sensors show a 1000/32768 µm raw quantum.

Both groups are disclosed and kept as one series. The quantity, unit, scale, height, cadence and processing are the same, and the float32 low-byte entropies overlap.

Two upstream quirks are kept as published and disclosed:

- Integer segments where SRC = GRO − TWD with whole-µm GRO: 3.26% of values.
- The provider's year-end re-zero: the last 11–12 values of each full 2024 series.

## Accepted output

- Primary series: `stem_radius_change_f32` (float32, little-endian, ieee754)
- Samples: 144 (2024: 72, 2025: 72), 74 distinct trees, 6 treatments
- Primary values: 7,159,042
- Primary bytes: 28,636,168
- Minimum sample: 13,391 values
- Median sample: 52,548 values
- Maximum sample: 52,560 values
- Stored value range: −1165.19 µm to 2479.0 µm
- Max dominant-value fraction: 0.032
- zlsim breadth: OK. The nearest family is `envidat_pfynwald_vpdrought_sapflux_density_f32` at distance 0.1149, with compression loss 0.0844.

## Judge checks

- `python3 tools/autocollect/gate.py staging/envidat_pfynwald_treenet_dendrometer_src_f32`: PASS, no warnings.
- `bash staging/envidat_pfynwald_treenet_dendrometer_src_f32/verify.sh`: exit 0. All 144 samples re-derived byte-exact by an independent csv.reader/struct path, with matching index min/max, sha256 and manifest totals. build.sh and verify.sh use only local zips; curl appears only in download.sh. No credentials in any script.
- Source spot check: I streamed 2025 messvars 8863 (TN) and 8900 (SC) from the zip. `float32(float(text))` matches the stored values with 0 mismatches (40,557 and 52,548 values). The metadata fields are tree, sensor and treatment only, with no personal data.
- Bytes (struct):
  - Diurnal shrink-swell is visible.
  - Exponents span 116–138, so the upper bytes are used.
  - SC values sit on the 3-decimal grid 99.66% of the time, TN 8.62%.
  - Low-byte entropy: SC 6.79–6.96 bits, TN 3.39–8.00 bits.
  - Integer values are 3.26% of the output and integer runs of 5 or more are 3.05% (longest 358).
  - 70/70 full 2024 series end with an 11–12 value re-zero tail after a 45–2479 µm jump.
  - The 6 SC sensor-id pairs shared across trees carry distinct data (≤ 0.04% equal values).
  - No duplicate diff signatures across samples.
- Rights: I fetched package_show live. It returns `cc-by` and DOI 10.16904/envidat.751 on package id 571cf7ad, with both zips public at the pinned sizes.
- Novelty: `novelty.py --url` (landing and resource) gives same-host matches only. `--terms` matches only the sibling sap-flux recipe. `--type`/`--instrument`/`--archive` give 0 same type and 0 same instrument line. No downstream matches.
