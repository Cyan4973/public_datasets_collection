# GFZ Potsdam Geomagnetic Activity Indices (CC BY 4.0): Planetary Kp (3-hourly, 1932-2025) and Hp30 (half-hourly, open-ended Hpo scale, 1985-2025) as Native Thirds-Lattice Integer Codes (index x 3), One Calendar Year per Sample, UInt8

- Candidate id: `gfz_kp_hp30_geomagnetic_index_thirds_codes_u8`
- Width: uint8
- Quantity: Kp, the planetary 3-hour geomagnetic activity index (quasi-logarithmic, 0o..9o in thirds, giving 28 levels, codes 0-27). Hp30 is the half-hourly Hpo index on the same thirds lattice but open-ended above 9 (codes 0 to about 40). Both are official GFZ Niemegk products derived from the ranges of horizontal geomagnetic disturbance at a global observatory network. Two series: kp_code (primary) and hp30_code.
- Source: https://kp.gfz.de/en/data
- Resources: https://kp.gfz.de/app/files/Kp_ap_since_1932.txt, https://kp.gfz.de/app/files/Hp30_ap30_complete_series.txt, https://doi.org/10.5880/Kp.0001, https://doi.org/10.5880/Hpo.0003
- License: CC-BY-4.0
- License evidence: https://kp.gfz.de/app/files/Kp_ap_since_1932.txt
- License quote: Kp file header: '# LICENSE: CC BY 4.0' / '# SOURCE: Geomagnetic Observatory Niemegk, GFZ Helmholtz Centre for Geosciences'. Hp30 file header: '# PURPOSE: This file distributes the Hp30 index and ap30 index of the geomagnetic Hpo index family' / '# LICENSE: CC BY 4.0'.
- Natural record: One calendar year of the index at its native cadence. Kp: 2920 or 2928 three-hour values per year, 94 complete years 1932-2025. Hp30: 17,520 or 17,568 half-hour values per year, 41 complete years 1985-2025. Kp and Hp30 are separate series.
- Estimated samples: 135
- Estimated primary values: 993,000
- Estimated download bytes: 60,800,000
- Estimated primary bytes: 993,000
- Decode path: Pure stdlib. curl the two fixed-width ASCII files (16.6 MB and 44.1 MB). Skip the 30 '#' header lines and split on whitespace (YYYY MM DD hh.h hh._m days days_m Kp ap D). code = round(value*3). Reject a year if any value is -1 or if |round(v*3)/3 - v| > 0.002. For Kp, keep only definitive D=1 rows; drop the incomplete current year. Write u8 per year. The ap/ap30 columns (up to 400) are not used.
- Novelty kind: new_modality
- Measurement type: geomagnetic_activity_index
- Instrument line: gfz_niemegk_kp_hpo_indices
- Archive collection: gfz_kp_gfz_de
- Novelty evidence: novelty.py --terms 'Kp index' geomagnetic matches only the continuous magnetometer families (usgs_geomag_observatory_minute_f32, earthscope_4p_mt i32, gfz_gracefo_fgm f64, icon_ivm). No geomagnetic activity index exists at any width. --type geomagnetic_activity_index --archive kp.gfz.de: 0 same-type, 0 same-archive. No kp.gfz.de URL in datasets/staging/attempts/pipeline. The nearest types are solar_activity_index (SILSO sunspot number f32) and ionosonde_scaled_characteristics u8.
- Homogeneity: Each series has one index, one cadence and one thirds lattice. Kp and Hp30 are never mixed. Kp is definitive Bartels-scale data since 1932. Hp30 is Hpo v3.0 throughout, from one file. Only complete calendar years are used.
- Risks: (1) Small volume, about 1 MB primary, but it is the complete natural population and above the floors (Kp 274,800 values with median 2920 per sample; Hp30 about 718,000 values with median 17,520). (2) Strict v2: low-cardinality autocorrelated ordinal series could sit near DWD okta/ww codes or ionosonde u8. Differences: 28 to about 40 quasi-log levels, 27-day solar-rotation and solar-cycle modulation, storm bursts. Kp and Hp30 may be flagged as sibling clones; if so, keep Kp alone. (3) The thirds-to-integer code is a lossless rescaling of the official lattice (legacy WDC format stores Kp x10 as integers); document it as native_numeric with the exact-lattice check.
- Probe evidence: HEAD Kp_ap_since_1932.txt: 200, Content-Length 16,649,802, Last-Modified 2026-12-15, Accept-Ranges bytes. A 3 KB range GET shows the license header, 30 header lines, the -1.000 missing marker and first row '1932 01 01 00.0 01.50 0.00000 0.06250 3.333 18 1'. HEAD Hp30_ap30_complete_series.txt: 200, Content-Length 44,134,863. A 6 KB range GET shows the CC BY 4.0 header, Hpo v3.0, DOI 10.5880/Hpo.0003 and first row '1985 01 01 00.0 00.25 ... 4.000 27 0'.

Proposed by the autocollect scout on 2026-12-16 (transcript `.data/pipeline/logs/scout_8bit/scout.20261216_085126_012181.jsonl`).
