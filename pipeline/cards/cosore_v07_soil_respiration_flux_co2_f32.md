# COSORE v0.7 Community Database of Continuous Automated-Chamber Soil Respiration: Per-Chamber Soil CO2 Flux Series (µmol m-2 s-1), Float32

- Candidate id: `cosore_v07_soil_respiration_flux_co2_f32`
- Width: float32
- Quantity: CSR_FLUX_CO2: soil-surface CO2 efflux (µmol CO2 m-2 s-1) measured by automated soil-respiration chamber systems (LI-8100A, LI-820, etc.), standardized by COSORE across ~82 site datasets.
- Source: https://github.com/bpbond/cosore
- Resources: https://github.com/bpbond/cosore/releases/download/v0.7/cosore-0.7.0.zip
- License: CC BY 4.0
- License evidence: https://github.com/bpbond/cosore
- License quote: README: 'Only free use data (CC BY 4) accepted.' The LICENSE member inside cosore-0.7.0.zip begins 'Creative Commons Attribution 4.0 International'.
- Natural record: One chamber port's time-ordered CSR_FLUX_CO2 series within one COSORE dataset (data_<dataset>.csv grouped by CSR_PORT). Ports are interleaved in the source CSV.
- Estimated samples: 500
- Estimated primary values: 8,000,000
- Estimated download bytes: 195,871,087
- Estimated primary bytes: 32,000,000
- Decode path: One curl of the 195,871,087-byte zip. zipfile reads /datasets/data_*.csv (82 members, 751 MB uncompressed). csv.DictReader picks CSR_PORT, CSR_TIMESTAMP_BEGIN and CSR_FLUX_CO2, dropping 'NA'. Group by port, keep time order, write '<f'. Drop ports with fewer than 1,000 values. Pure stdlib.
- Novelty kind: new_quantity
- Measurement type: soil_respiration_flux
- Instrument line: automated_soil_chamber_irga_cosore
- Archive collection: cosore_github_release
- Novelty evidence: novelty.py --url https://github.com/bpbond/cosore --terms cosore 'soil respiration': no recipe, registry, ledger or downstream matches (GitHub host only). novelty.py --type soil_respiration_flux: no existing family. Vocabulary has eddy_covariance_flux (tower, 64-bit) and soil_moisture_grid, but no chamber soil efflux.
- Homogeneity: One quantity and unit (COSORE-standardized µmol m-2 s-1), one generation process (closed dynamic automated chambers with IRGA, fluxes fitted per measurement). Sites and ecosystems differ in level, but this is the same physical regime and lattice-free float values.
- Risks: Decimal precision varies by contributor: some datasets give 2 decimals (1.19), others full doubles. Each port series is irregularly spaced (chamber cycling, gaps). The release is from 2020 and the database is not institutionally archived, but the GitHub release asset is pinned. Some datasets may lack CO2 flux or be very short; filter those. Ancillary columns (CSR_T5, CSR_SM10, CSR_DRY_CO2) must not be mixed in.
- Probe evidence: HEAD/range on the release asset: size 195,871,087. Central directory parsed via range requests: 93 entries, 82 /datasets/data_*.csv members totaling 751,224,717 bytes uncompressed (largest LIANG 100 MB, LIU 93 MB). Inflated heads of data_d20190821_LIU.csv and data_d20190830_LIANG.csv show columns CSR_PORT, CSR_TIMESTAMP_BEGIN, CSR_FLUX_CO2, ... with values 0.41-2.67. LICENSE member: CC BY 4.0 text.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_32bit/scout.20261130_025902_272402.jsonl`).
