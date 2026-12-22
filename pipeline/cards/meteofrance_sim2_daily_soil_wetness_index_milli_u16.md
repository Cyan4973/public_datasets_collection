# Météo-France SIM2 (SAFRAN-ISBA-MODCOU) Daily Hydrological Reanalysis over France (data.gouv.fr 'Données changement climatique - SIM quotidienne', Licence Ouverte v2.0): Per-Cell Daily Soil Wetness Index (SWI) of the ISBA Land-Surface Model on the 9,892-Cell 8 km SAFRAN Grid, Exact 0.001 Text Lattice as UInt16 Milli-SWI, Cell-Major Native File Order, One Complete Calendar-Year File per Sample

- Candidate id: `meteofrance_sim2_daily_soil_wetness_index_milli_u16`
- Width: uint16
- Quantity: SWI column of QUOT_SIM2_<year>.csv.gz: the ISBA soil wetness index (dimensionless, (w - w_wilt)/(w_fc - w_wilt) of the root zone, can exceed 1). The text has up to 3 decimals with trailing zeros trimmed, so it is emitted exactly as round(SWI*1000) in uint16 (probe range 90..1320). Values stay in the file's native order: cell (LAMBX, LAMBY) major, then date.
- Source: https://www.data.gouv.fr/datasets/donnees-changement-climatique-sim-quotidienne
- Resources: https://meteofrance.s3.sbg.io.cloud.ovh.net/data/REF_CC/SIM/QUOT_SIM2_2023.csv.gz, https://meteofrance.s3.sbg.io.cloud.ovh.net/data/REF_CC/SIM/QUOT_SIM2_1985.csv.gz, https://www.data.gouv.fr/api/1/datasets/6569b27598256cc583c917a7/
- License: Licence Ouverte / Open Licence v2.0 (Etalab), license id 'lov2' on data.gouv.fr
- License evidence: https://www.data.gouv.fr/api/1/datasets/6569b27598256cc583c917a7/
- License quote: data.gouv.fr dataset 'Données changement climatique - SIM quotidienne' (organization Météo-France): "license": "lov2" (Licence Ouverte v2.0, a permissive attribution-only open licence compatible with CC BY)
- Natural record: One published annual file QUOT_SIM2_<year>.csv.gz: all 9,892 SAFRAN cells x every day of that calendar year. The SWI column in native row order is one sample of about 3.61M values. Partial years (1958 starts 1 Aug, the current year, the 'latest' file) are excluded.
- Estimated samples: 23
- Estimated primary values: 83,100,000
- Estimated download bytes: 3,200,000,000
- Estimated primary bytes: 166,200,000
- Decode path: Pure stdlib: gzip plus line split on ';'. Assert the fixed 29-column header and the column index of SWI. Parse each SWI field as a decimal string, assert at most 3 decimals and a value in [0, 65.535], and emit int(round(x*1000)) as little-endian uint16 in file order. Check that every year has the same cell count (9,892) and that each cell has 365 or 366 consecutive dates. Blank SWI fields are fatal (none expected for SWI; SSWI_10J is blank in 1958).
- Novelty kind: new_source
- Measurement type: soil_wetness_index_model_field
- Instrument line: Météo-France SIM2 SAFRAN-ISBA-MODCOU hydrometeorological reanalysis
- Archive collection: meteofrance-ref-cc-sim
- Novelty evidence: novelty.py --url on the meteofrance OVH REF_CC/SIM prefix with --terms SIM2 safran meteo-france matched only 'same host only, 1 recipe' (meteofrance_rs_hr_ascent_pressure_pa_i32, radiosonde, a different dataset). No term, registry, ledger or downstream matches. --type soil_wetness_index_model_field and --archive meteofrance-ref-cc-sim return 0. Existing soil-moisture families are different processes: satellite/agro grids (esacci_sm f32, fao_wapor3 permille i16, which is in the pipeline), in-situ TDT (ukceh_cosmos i16), and the DWD nFK u8 model. None is a multi-decade daily land-surface-model reanalysis.
- Homogeneity: One variable (SWI), one model chain (SIM2 SAFRAN-ISBA), one grid (9,892 cells, Lambert II extended), one daily cadence, one 0.001 text lattice, one file layout from 1958 to 2026 (the header was identical in the 1958, 1985, 2005 and 2023 probes). Suggested subset: 23 complete years, every third year 1959-2025, to keep the download near 3.2 GB under the 5 GB cap. Taking all 67 complete years would be about 9.3 GB.
- Risks: (1) Strict v2: SWI is a smooth recession-and-rise series (zlib 1.61x, xz 2.26x on a 221-cell probe, 1.9% zero deltas). It could sit near other smooth 16-bit soil or snow station series (COSMOS VWC i16, SNOTEL SWE i16) or the WaPOR permille grid. This is the main risk. (2) Kept-per-downloaded ratio is about 5% (one of 29 columns in a 138 MB gz per year). The absolute primary output (~166 MB) is large and there is no column-projected source. (3) The sample unit concatenates per-cell 365-day series in published file order, which is the native file order, not a local re-tiling. (4) Other columns were rejected: drainage and runoff in tenths of mm fit in 8 bits (hollow at u16); Q, DLI and SSWI_10J are noisier generic floats (zlib 1.14-1.22).
- Probe evidence: The data.gouv.fr API lists 84 resources, including QUOT_SIM2_1958..2026 and 'latest' on meteofrance.s3.sbg.io.cloud.ovh.net, with license 'lov2'. HEAD: 2023 file 137,392,458 B; 1985 file 140,112,140 B; 1958 file 52,798,506 B (partial year from 19580801). One-byte range GET with -L returned 206. A partial gunzip of the first 3 MB of the 2023 file gave 80,564 rows over 221 cells: SWI decimals {3: 72,551, 2: 7,187, 1: 826}, min 0.09, max 1.32, 1,183 distinct values, zlib 1.61, xz 2.26 as uint16 milli.

Proposed by the autocollect scout on 2026-12-22 (transcript `.data/pipeline/logs/scout_16bit/scout.20261222_013715_160362.jsonl`).
