# DWD CDC 10-minute global radiation GS_10 uint16 development

## Outcome

Accepted `dwd_cdc_10min_solar_global_radiation_gs10_decijcm2_u16`: measured surface global (shortwave) radiation from the German DWD automatic station network. Each value is a 10-minute sum (GS_10, J/cm2), stored losslessly as uint16 counts of 0.1 J/cm2.

This is the corpus's first in-situ measured surface-irradiance family. It differs from these neighbours:
- `nrel_nsrdb_vietnam_2016_hourly_ghi_i16`: satellite-modelled (PSM), hourly, W/m2.
- `open_meteo_*_radiation` and `nasa_power_daily_solar_flux`: model or reanalysis extracts.
- `dwd_cdc_hourly_sunshine_duration_u8`: a different quantity (sunshine minutes).

Strict v2 measured verdict: OK.
- Nearest family: `unidata_nexrad_level2_khgx_beryl_zdr_u16` at fdist 0.304.
- best_bf 4.45, top op `zl.sparse_num`, transformer gap +0.87%.
- Not a clone.

## Source and rights

- Source: DWD Climate Data Center open data, `observations_germany/climate/10_minutes/solar/historical/`, the quality-controlled per-station historical product.
  - 2010-2019 decade files are dated 03-Dec-2021.
  - 2020-2025 files are dated 09-Apr-2026 and are refreshed yearly. Names are rediscovered from the live listing; drift against `scripts/pinned_files.tsv` is reported, and `STRICT_PIN=1` refuses it.
- Selection uses the per-station `Metadaten_Parameter` GS_10 intervals (329 metadata zips, 1.6 MB). The listing held 1,052 hist zips: 454 pre-2010 (excluded), 311 for 2010-2019 and 287 for 2020-2025. 246 files were selected (123 per window, 494,788,685 bytes), and one stale superseded copy (04642 20200101_20230821) was dropped.
- License: CC BY 4.0. The CDC-wide `Terms_of_use.txt` (143 bytes, sha256 `85a0a5765c179c025c664603f76a5c27584cd716a4ae332c8147a111ea39ae73`) reads: "The Creative Commons BY 4.0 - Licence "CC BY 4.0" apply ... (Status: May 2024)". DWD is cited for attribution.
- Anonymous HTTPS, no credentials, no personal data.

## Shape and conversion

- Natural record: one station historical product file, `produkt_zehn_min_sd_<begin>_<end>_<id>.txt` inside `10minutenwerte_SOLAR_<id>_<begin>_<end>_hist.zip`.
- The GS_10 column is emitted in native time order. Only rows dated inside the file-name period count.
- `-999` rows are dropped and counted; gaps are not filled.
- Every value must match `^[0-9]+\.[0-9]$`. It is converted with `int(round(float(x)*10))` and written as `<H`.
- A negative or off-lattice value rejects the whole file. None occurred, so no clamping was needed.
- A file is kept when its valid share is >= 0.90, it has >= 10,000 values and >= 50 distinct values, and no value reaches 80%.
- DS_10, SD_10 and LS_10 are never emitted. There is a single primary series.

## Accepted output

- Files planned: 246. Kept: 229 (115 for 2010-2019, 114 for 2020-2025), from 123 stations, 106 of them in both disjoint windows.
- Rejected: 17, all for a valid GS_10 share of 0.065..0.867.
- Primary values: 91,225,573. Primary bytes: 182,451,146.
- Sample size: minimum 16,162, median 315,510, maximum 525,657 values.
- Rows read: 101,840,463. In period: 98,593,312. Missing dropped: 3,193,585.
- Out-of-period rows dropped: 3,247,151. 2,287 of them held valid values: rows dated before the begin date in 00342 and 02485.
- Value range: 0..772 deci-J/cm2, 760 distinct overall.
- Overall zero fraction: 0.500. Quantiles: q0.5 = 0, q0.9 = 279, q0.99 = 510.
- QN: 3 for 99.99% of in-period rows (2 for the rest).

## Judge checks

- `gate.py` PASS with no warnings.
- The judge ran `verify.sh` independently: `verify ok: samples=229 bytes=182451146`. It uses a csv and digit-arithmetic re-derivation, different from the build's float path, and checks bytes, index fields, sha256 and manifest totals.
- Byte check: 8 samples were decoded with `struct` and compared against a separate judge parse of the source text. All match exactly.
  - The hourly-mean profile peaks at 10-11 UTC, consistent with the UTC timestamps.
  - Mountain stations (Zugspitze, Oberstdorf) run highest.
  - The max of 772 (Oberstdorf, 2011-05-28) is a sustained run flagged QN=3 by DWD and is kept as published.
- Duplicate check:
  - No repeated sha256.
  - A sunrise-anchored 60-value segment fingerprint over all 229 samples found at most 5 shared days between any two stations, out of about 2,900. No near-duplicate stations.
- Homogeneity: the three device-hint classes (pyranometer 63, SCAPP 64, none listed 102) have matching zero fraction, mean non-zero value, last-digit distribution, |diff| distribution and zlib ratio (about 2.9-3.1). They form one regime.
- Novelty:
  - `novelty.py --terms` found no hits apart from the candidate itself.
  - `--url` crashed on a bracketed URL elsewhere in the corpus (tooling bug). A manual grep of `datasets/`, `attempts/` and `pipeline/` found no use of `10_minutes/solar`.
  - The downstream 16-bit pool holds only the modelled `ghi_i16`.
  - Labelled `new_source`.
- Rights: the judge read the local `Terms_of_use.txt` and its sha256 matches. The recipe scripts contain no credentials.
