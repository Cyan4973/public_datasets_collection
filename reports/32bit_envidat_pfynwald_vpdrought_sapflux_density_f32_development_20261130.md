# EnviDat Pfynwald VPDrought sap flux density float32 development

## Outcome

Accepted `envidat_pfynwald_vpdrought_sapflux_density_f32`. It collects heat-ratio-method sap flux density from Implexx IX-SF30 sensors on Scots pines in the WSL Pfynwald VPDrought experiment (Valais, Switzerland), 2024-2025. The values are 10-minute readings in cm3 cm-2 h-1.

This is the corpus's first sap-flow (plant water transport) quantity at any width. The registry, ledger and downstream corpus have no sap-flow material. Novelty kind: `new_quantity`. Measured breadth is `OK`. The nearest family is `physionet_eit_thorax_images_f32` at feature distance 0.092 with compression loss 0.11. `stereo_a_impact_mag_rtn_bfield_f32` compresses the same way (loss 0.006) but sits at feature distance 0.104-0.116, so no neighbour is both compression-equivalent and statistically close.

## Source and rights

- Source: EnviDat package `a9e439e5-827a-40a7-956c-1a05699e6adc`, titled "Pfynwald VPDrought experiment sap flow parameter", DOI 10.16904/envidat.750. The CKAN slug `pfynwald-vpdrought-experiment-stem-radius-changes-treenet` is historical.
- Resources:
  - `pfynwald_vpdrought_sapflow_10Minutes_2024.zip`: 53,546,175 bytes, S3 ETag MD5 `5941dd038e035f7afce6db77aaea109c`, sha256 `03d471569a2812eeefb3b468bb39aecaa77675921910ee165b6bee85dff76755`.
  - `pfynwald_vpdrought_sapflow_10Minutes_2025.zip`: 53,424,631 bytes, MD5 `7bef31a2d7061e3b33093d69d0eb6487`, sha256 `6860d583b320500fbdb9bad7757a458982707c0fee40cbd590c346f3e7056a1d`.
- Members used, with CRC32 pinned:
  - 2024: `<year>/pfynwald_vpdrought_sapflow_10Minutes_<year>.txt` (307,098,623 B), plus the metadata txt (88 messvars).
  - 2025: the same 10-minute txt (319,002,410 B), plus the metadata txt (90 messvars).
- License: CC BY 4.0. package_show reports `license_id = cc-by` and `license_url = https://creativecommons.org/licenses/by/4.0/`, and both resources are `restricted.level = public`. `download.sh` re-checks the license, DOI, title and resource pins on every run.
- Cite Peters, Gisler, Trotsiuk et al. (2026), EnviDat.

## Shape and conversion

One natural record is one probe-depth channel (`SFD_Inner_n` or `SFD_Outer_n` of one tree) for one calendar year, matching the publisher's yearly files.

The 10-minute CSV member is streamed from the zip and never extracted. `messval` is the providers' processed sap flux density: heat ratio method, thermal-diffusivity and misalignment corrections, datacleanr cleaning. It is printed as about 15-digit R float64 text and rounded once to IEEE float32 little-endian. The cast is lossy at about 6e-8 relative, as declared in the manifest. Index min/max are computed from the stored float32 values.

Missing-value and quality handling:
- `corrected/removed` rows are dropped: 669,016 rows (7.3%); only 36 of them carried a number.
- Provider `interpolated/interpolated` gap-fill rows are kept as published: 24,402 rows (0.26%).
- Gaps carry no sentinel and are not interpolated locally; `missing_slots` and `gap_runs` are recorded per sample.
- Unknown flag pairs, aggregations, duplicate timestamps and off-lattice timestamps are fatal.

Every metadata messvar is selected: 88 in 2024 and 90 in 2025, with 0 skipped and 0 unselected rows. The build enforces species, unit and imp_name. Inner and outer depths (0.5 and 1.5 cm) share one series and never share a sample.

## Accepted output

- Primary samples: 178 (2024: 88, 2025: 90; inner 89, outer 89)
- Treatments: control 36, irrigation 36, irrigation_vpd 36, roof 36, roof_vpd 34. That is 45 trees, 46 sensor ids and 15 installations.
- Primary values: 8,554,806
- Primary bytes: 34,219,224 (from 106,970,806 downloaded bytes)
- Minimum sample: 11,122 values (tree 671, starting 2024-10-09)
- Median sample: 49,095 values
- Maximum sample: 52,516 values
- Stored float32 range: -1.4998 to 35.7249 cm3 cm-2 h-1
- Negative values kept: 687,891 (8.0%)
- Maximum dominant-value fraction: 0.017

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **verify.sh:** rerun by the judge (exit 0). It re-derived all 178 samples independently, byte for byte, and checked sha256, stored-f32 min/max, manifest totals, floors and degeneracy.
- **Run freshness:** the download log postdates the current `download.sh`, and the build and verify logs postdate the last manifest edit. `build.sh` reads only local files.
- **Bytes (struct, 6 samples):**
  - Values are continuous: 39k-50k distinct values per sample, low-byte entropy about 7.99.
  - Exponent bytes 123-131 match IEEE f32 for the observed magnitudes.
  - The diurnal transpiration cycle is visible, with plausible HRM magnitudes.
  - Near-zero values repeat on a few discrete levels, which is thermistor quantization in the source.
- **Lower floor:** the -1.5 floor was checked with a global histogram. The tail thins smoothly (15-51 values per 0.01 bin below -1.40) and shows no pile-up, so the providers removed values below -1.5 rather than clamping them.
- **Inner/outer redundancy:** inner and outer depths of one tree correlate at r = 0.985-0.996. Six 2025 trees, time-aligned from the source, correlate with each other at a median of 0.836 (max 0.988). The paired depths share at most 0.02% identical values and have amplitude ratios of 0.59-2.97. They are correlated channels, not duplicates. No duplicate sample hashes.
- **Rights:** live `package_show` re-queried by the judge; CC BY 4.0 applies at package level to both public resources. No credentials in the scripts and no personal data.
- **Novelty:** checked with `novelty.py` by URL, terms (sapflow, sap flux, heat ratio, implexx, sapfluxnet, pfynwald), `--vocabulary` and `--type`/`--instrument`/`--archive`. The only hits are this recipe, the staging dendrometer sibling (a different quantity and sensor), the unrelated SnowMicroPen recipe on the same host, and the unrelated TESS `SAP_FLUX` term.
