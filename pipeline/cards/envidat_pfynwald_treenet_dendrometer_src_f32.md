# WSL TreeNet Pfynwald VPDrought Experiment High-Precision Point-Dendrometer Stem Radius Change (Natkon, 10-min, µm, 69 Scots Pines, 2024-2025), Float32

- Candidate id: `envidat_pfynwald_treenet_dendrometer_src_f32`
- Width: float32
- Quantity: 'Stem dendrometer signal, point automatic' (stem radius change, µm, LM quality level). Each tree's 10-minute series shows diurnal shrink-swell from stem water status superimposed on seasonal radial growth.
- Source: https://www.envidat.ch/dataset/pfynwald-vpdrought-experiment-stem-radius-change-treenet
- Resources: https://www.envidat.ch/dataset/571cf7ad-edda-4e1f-9e9d-45014c39a9e2/resource/425594e2-7210-49a8-82b7-1bdfc4cbaf33/download/pfynwald_vpdrought_dendrometer_2024.zip, https://www.envidat.ch/dataset/571cf7ad-edda-4e1f-9e9d-45014c39a9e2/resource/cea43ffe-6437-4b0e-8d58-398026cbde41/download/pfynwald_vpdrought_dendrometer_2025.zip
- License: CC BY 4.0
- License evidence: https://www.envidat.ch/api/action/package_show?id=pfynwald-vpdrought-experiment-stem-radius-change-treenet
- License quote: EnviDat package metadata: license_id 'cc-by', license_title 'Creative Commons Attribution (CC-BY 4.0)', license_url 'https://creativecommons.org/licenses/by/4.0/' (DOI 10.16904/envidat.751)
- Natural record: One tree's annual 10-minute stem-dendrometer series: one messvar_id of variable 'Stem dendrometer signal' in one yearly file, 52,560 values.
- Estimated samples: 138
- Estimated primary values: 7,250,000
- Estimated download bytes: 124,274,972
- Estimated primary bytes: 29,000,000
- Decode path: curl two zips (61.8 and 62.5 MB). zipfile reads pfynwald_vpdrought_dendrometer_10Minutes_<yr>.txt (CSV: messvar_id,variable,aggregation,messtime,messval,unit,valtype,quality_flag; about 665 MB uncompressed each) and the metadata txt, which maps messvar_id to varname_name. Keep the messvar_ids whose varname is 'Stem dendrometer signal, point automatic' (69 per year; exclude TWD and accumulated growth, which are derived). Write messval as '<f' in time order, with a declared NA policy. Pure stdlib.
- Novelty kind: new_quantity
- Measurement type: stem_radius_dendrometer
- Instrument line: natkon_point_dendrometer_treenet
- Archive collection: envidat
- Novelty evidence: novelty.py --url <envidat landing> --terms dendrometer treenet 'stem radius' pfynwald: no recipe, registry, ledger or downstream matches. The only shared host is slf_envidat_wfj_snowmicropen_force_i16, a different material. novelty.py --type stem_radius_dendrometer: none. The vocabulary has forest_inventory_measurements (FIA tree tables) and canopy_height_raster, but no continuous tree-physiology time series.
- Homogeneity: One site, one species (Pinus sylvestris), one sensor type (Natkon point dendrometers at 1.5 m), one variable and unit (µm, 10-min, LM data level). Treatments (control/irrigation/roof/VPD) change the signal amplitude, not the measurement regime.
- Risks: Some rows are gap-filled ('corrected, fill', about 3% in the probe) or QC-corrected. Values are offset-corrected floats with about 6 decimals, 14k-52k distinct per tree-year, so they are not hollow quantized codes. There are long night/winter plateaus. The sibling sap-flow candidate comes from the same experiment, but it is a different sensor and quantity. Do not use the PANGAEA TreeNet hourly release: it is a cumulative growth curve and weak. Do not add TWD/GRO, which are derived from this signal.
- Probe evidence: EnviDat package_show: 2 resources (61,781,663 and 62,493,309 bytes). Central-directory listing via range on both zips: 10Minutes txt about 665.6 MB uncompressed, plus 1Day and metadata txt. The metadata (208 lines) lists 69 'Stem dendrometer signal', 69 accumulated-growth and 69 TWD messvars. Inflated the first ~20 MB of the 2025 10-min file: 354k rows, all 'value' variable. Per-tree counts are 40.5k-52.56k rows, ranges e.g. -721.8..210 µm, 14k-52k distinct values.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_32bit/scout.20261130_025902_272402.jsonl`).
