# WSL Pfynwald VPDrought Experiment Heat-Ratio Sap Flux Density (Implexx IX-SF30, Inner/Outer Needle, 10-min, cm3 cm-2 h-1, 45 Scots Pines, 2024-2025), Float32

- Candidate id: `envidat_pfynwald_vpdrought_sapflux_density_f32`
- Width: float32
- Quantity: 'Stem sapflow detail': sap flux density (cm3/cm2/h) from heat-ratio-method sap-flow probes at breast height. It is corrected for thermal diffusivity and probe misalignment, with separate inner and outer measurement depths.
- Source: https://www.envidat.ch/dataset/pfynwald-vpdrought-experiment-stem-radius-changes-treenet
- Resources: https://www.envidat.ch/dataset/a9e439e5-827a-40a7-956c-1a05699e6adc/resource/6a0cd3b8-8e29-4b85-9296-86196808fd32/download/pfynwald_vpdrought_sapflow_10minutes_2024.zip, https://www.envidat.ch/dataset/a9e439e5-827a-40a7-956c-1a05699e6adc/resource/455662d6-f0b7-4ea8-8cb6-d31eb714952e/download/pfynwald_vpdrought_sapflow_10minutes_2025.zip
- License: CC BY 4.0
- License evidence: https://www.envidat.ch/api/action/package_show?id=pfynwald-vpdrought-experiment-stem-radius-changes-treenet
- License quote: EnviDat package metadata (title 'Pfynwald VPDrought experiment sap flow parameter', DOI 10.16904/envidat.750): license_id 'cc-by', license_url 'https://creativecommons.org/licenses/by/4.0/'
- Natural record: One probe-depth channel's (SFD_Inner_n / SFD_Outer_n of one tree) annual 10-minute sap flux density series: one messvar_id in one yearly file, 52,560 rows, about 92% valid.
- Estimated samples: 200
- Estimated primary values: 9,600,000
- Estimated download bytes: 106,971,000
- Estimated primary bytes: 38,400,000
- Decode path: curl two zips (53.5 MB each). zipfile reads <yr>/pfynwald_vpdrought_sapflow_10Minutes_<yr>.txt (CSV: messvar_id,aggregation,messtime,messval,valtype,quality_flag; 319 MB uncompressed) and the metadata txt (messvar_id to tree, treatment, inner/outer). Group by messvar_id, keep time order, convert messval to '<f'. 'NA' rows are flagged 'removed' and need a declared policy (drop, or NaN). Pure stdlib.
- Novelty kind: new_quantity
- Measurement type: sap_flux_density
- Instrument line: implexx_ix_sf30_heat_ratio_sapflow
- Archive collection: envidat
- Novelty evidence: No sap-flow material anywhere: novelty.py term checks for dendrometer/pfynwald/treenet returned no recipe, registry, ledger or downstream hits. The vocabulary has no sap-flow or plant-water-transport type. SAPFLUXNET (Zenodo) is the usual source and is currently unreachable (Zenodo 403). This EnviDat source is distinct from it.
- Homogeneity: One site, species, sensor model (IX-SF30 heat ratio), unit (cm3/cm2/h) and processing chain. Inner and outer depths are the same quantity, with different typical magnitudes but the same regime. Treatments differ only in amplitude.
- Risks: This is a second family from the same Pfynwald experiment as the dendrometer candidate, though with a different sensor and physical quantity. If only one is wanted, prefer the dendrometer (more samples). Values are processed (R workflow) rather than raw heat-pulse temperatures, but they are a stable published operational product. Small negative values near zero flow are possible. About 8% NA, with winter 'removed' blocks at series starts. Processed doubles are printed with 15 digits, so the f32 cast is lossy at about 1e-7 relative; the stored-dtype min/max rule applies.
- Probe evidence: EnviDat package_show: 2 resources (53,546,175 and 53,424,631 bytes). The 2025 zip central directory shows a 10Minutes txt of 319,002,410 bytes uncompressed plus a metadata txt (10 kB). The metadata head shows 'Stem sapflow detail, cm3/cm2/h' with SFD_Inner/Outer per tree. Inflated the first 16 MB compressed (1.405M rows, 26 complete messvars): each has 52,560 rows, 46.7k-51.7k non-NA, ranges about -1.5..26 cm3/cm2/h, 40k-47k distinct values per series. Flags: corrected/good 1.30M, removed 99k, interpolated 8k.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_32bit/scout.20261130_025902_272402.jsonl`).
