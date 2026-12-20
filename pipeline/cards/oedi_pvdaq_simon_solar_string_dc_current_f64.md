# NREL PVDAQ 2023 Solar Data Prize, System 9069 (Simon Solar Farm, 38.7 MW fixed-tilt, Social Circle GA; OEDI, CC BY 4.0): Per-String Combiner-Box DC Current (A), 15-min, 2016-02 to 2022-08, One Complete String Record per Sample, Float64

- Candidate id: `oedi_pvdaq_simon_solar_string_dc_current_f64`
- Width: float64
- Quantity: Measured DC current of one PV string (19 modules) at its combiner-box input, in amperes, every 15 minutes. Daytime values follow the irradiance curve on a 0.01 A decimal lattice, with computed-double artifacts such as 0.1499999999999999 that show the source values are float64. Nights are exact zeros or held offsets such as 0.19 A, and there are sample-and-hold stale runs.
- Source: https://data.openei.org/submissions/4568
- Resources: https://oedi-data-lake.s3.amazonaws.com/?list-type=2&prefix=pvdaq/2023-solar-data-prize/9069_OEDI/data/, https://oedi-data-lake.s3.amazonaws.com/pvdaq/2023-solar-data-prize/9069_OEDI/data/9069_Combiner%20DC%20Input_01.01.01_DC%20CURRENT%20STRING%2001%20(A).csv, https://oedi-data-lake.s3.amazonaws.com/pvdaq/2023-solar-data-prize/9069_OEDI/metadata/9069_system_metadata.json, https://raw.githubusercontent.com/openEDI/documentation/main/pvdaq.md
- License: CC BY 4.0
- License evidence: https://data.openei.org/submissions/4568
- License quote: The OEDI submission 'Photovoltaic Data Acquisition (PVDAQ) Public Datasets' (DOI 10.25984/1846021) lists s3://oedi-data-lake/pvdaq/2023-solar-data-prize/ among its resources, and its JSON-LD declares "license": "https://creativecommons.org/licenses/by/4.0/". The OEDI PVDAQ doc also says: 'All Data for PVDAQ and DOE Solar Data Prize is covered under the DOI:10.25984/1846021'.
- Natural record: One string's complete published record: one CSV per string, 'measured_on,<channel>' rows at 15-min cadence from 2016-02-17 to 2022-08-01, about 220k values per string (file sizes 2.6-6.1 MB).
- Estimated samples: 104
- Estimated primary values: 23,000,000
- Estimated download bytes: 560,000,000
- Estimated primary bytes: 185,000,000
- Decode path: curl the selected CSVs from the anonymous OEDI S3 bucket (list via list-type=2 with continuation tokens; URL-encode the spaces and parentheses in the keys). Pure-stdlib Python: csv split, float(column 2), struct.pack('<d'); empty cells handled under an explicit missing-value policy. Subset: the 'DC CURRENT STRING 01 (A)' file of every other combiner, in sorted combiner order, about 104 of the 207 combiners (all 207 STRING-01 files total 1.10 GB).
- Novelty kind: new_quantity
- Measurement type: pv_string_dc_current
- Instrument line: utility-scale PV combiner-box string current monitoring (Simon Solar Farm SCADA)
- Archive collection: oedi-data-lake/pvdaq/2023-solar-data-prize
- Novelty evidence: novelty.py --terms pvdaq 'solar data prize' oedi-data-lake/pvdaq: no recipe, registry or ledger matches. The vocabulary has no PV generation or string-current type: the only PV-related types are pv_electroluminescence_image (u8) and the DEA fractional-cover raster, and solar_irradiance_resource is NSRDB i16. OEDI is used locally only by oedi_inspire_agrivoltaic_ground_irradiance_f64, which is simulated irradiance and a different submission.
- Homogeneity: One plant, one quantity (string DC current in A), one sensor channel type, one 15-min cadence, every sample the same string position (STRING 01) on different combiners. Combiner Output, Inverter DC Input and all other channels are excluded. Strings are physically identical (19 modules), so the scale and lattice are uniform.
- Risks: (1) Width-honesty challenge: most values are 2-decimal amps (0-18 A) that a judge could call u16 centi-amp codes. Counter: about 5% are full-mantissa computed doubles (0.1499999999999999, 0.8499999999999999) that no integer code can reproduce, and the source representation is decimal text of doubles. Under 3% of non-zero values are float32-exact. (2) Sibling strings are statistically similar, so diversity across samples is moderate (seasonal and degradation differences, stale-hold episodes). (3) About 45% exact zeros plus long held runs: verify must allow high fill without tripping the >=80% single-value warning per sample. (4) Possible Strict v2 proximity to other run-heavy f64 series (for example the AEMO price runs), though the diurnal zero/ramp structure is distinctive.
- Probe evidence: S3 listing: 9069_OEDI/data holds 3,088 objects, 2,522 of them 'Combiner DC Input ... DC CURRENT STRING NN (A).csv' (13.31 GB total, 2.59-6.14 MB each), 207 STRING-01 files (1.0976 GB). One-byte range GET on 01.01.01 STRING 01 returned HTTP 206, 1 byte. Tail of 01.02.05 ends 2022-08-01 00:00:00,0.19, and its head starts 2016-02-17 18:15:00,9.79. Two 400 KB mid-file range probes (15.1k values each): decimals 1-2 for 95%, 15-16-digit artifacts for 5%, f32-exact 47-49% (almost all zeros), 1.6-1.7k distinct values, about 45% zeros, 45-46% adjacent repeats, packed f64 zlib 6.1-6.3x and xz 8.1-8.3x. Metadata JSON returned HTTP 206: 'Simon Solar Farm', 38,687 kW DC, 19 modules per string.

Proposed by the autocollect scout on 2026-12-20 (transcript `.data/pipeline/logs/scout_64bit/scout.20261220_132341_399166.jsonl`).
