# MAVEN NGIMS (Neutral Gas and Ion Mass Spectrometer, GSFC) Level-1B Neutral-Mode Orbit Files: Raw Per-Integration Detector Counts across the Multiplexed Mass-Scan Cycle (27 ms steps, Mars upper atmosphere 2014-2025), UInt32

- Candidate id: `nasa_pds_maven_ngims_l1b_neutral_counts_u32`
- Width: uint32
- Quantity: NGIMS quadrupole mass spectrometer raw detector counts per ~27 ms integration step (L1B 'counts' column), stepping through a repeating mass list (m/z 2..46 plus special channels) during closed-source/open-source neutral (csn/osnb) measurement cycles through each periapsis pass; heavy-tailed, 0 to >3e5 per step
- Source: https://atmos.nmsu.edu/PDS/data/PDS4/MAVEN/ngims_bundle/
- Resources: https://atmos.nmsu.edu/PDS/data/PDS4/MAVEN/ngims_bundle/l1b/, https://atmos.nmsu.edu/PDS/data/PDS4/MAVEN/ngims_bundle/l1b/collection_ngims_l1b_inventory.csv, https://atmos.nmsu.edu/PDS/data/PDS4/MAVEN/ngims_bundle/l1b/2016/02/mvn_ngi_l1b_osnb-18712_20160201T013651_v09_r01.csv, https://atmos.nmsu.edu/PDS/data/PDS4/MAVEN/ngims_bundle/ngims_readme.txt
- License: CC0-1.0 (NASA science data license for NASA-led mission data)
- License evidence: https://science.data.nasa.gov/about/license
- License quote: Unless the data file is marked with a restrictive notice or license, data that is provided from a NASA-led mission including observations, engineering, calibration, and auxiliary data are licensed as Creative Commons Zero. There are no restrictions on the usage of these data.
- Natural record: One NGIMS L1B osnb orbit product (mvn_ngi_l1b_osnb-<orbit>_<date>_v09_r01.csv), i.e. one periapsis-pass neutral measurement sequence; primary series = the integer 'counts' column in file (time) order
- Estimated samples: 300
- Estimated primary values: 10,500,000
- Estimated download bytes: 3,700,000,000
- Estimated primary bytes: 42,000,000
- Decode path: curl the CSV; Python csv module; take column 'counts' (index 13) as int, assert 0<=v<2^32 and integral; write little-endian uint32 via array('I'). Optionally keep only focus_mode in {csn,osnb} rows (both present in each osnb file) or document both; t_unix/mass/focus_mode may be emitted as auxiliary.
- Novelty kind: new_modality
- Measurement type: planetary_neutral_mass_spectrometer_counts
- Instrument line: MAVEN NGIMS quadrupole mass spectrometer (NASA GSFC), closed/open-source neutral mode, pulse-counting detector
- Archive collection: nasa_pds_atmospheres
- Novelty evidence: novelty.py --url ngims_bundle: only same-host matches (Juno MWR u16, InSight APSS f32, Cassini CIRS i16) — different instruments; terms NGIMS/MAVEN only hit the f64 MAVEN ROSE DSN tracking recipe (different instrument and quantity). No NGIMS entries in datasets/, attempts/dataset_status.tsv or pipeline/candidates.tsv. Closest vocabulary type mass_spectrum_ion_abundance has only a u16 Agilent GC-MS family; no planetary neutral mass spectrometer counts at any width.
- Homogeneity: One instrument (NGIMS QMS), one detector mode, one unit (raw counts per 27 ms step), one product type (L1B osnb). The stream interleaves the instrument's own csn and osnb neutral cycles; both are the same counts quantity on the same detector. Exclude osion (ion mode) products entirely. Sample orbits evenly across the 2,468-product inventory (74 in 2014, 685 in 2015, 866 in 2016, 675 in 2017, ~20/yr thereafter).
- Risks: Poor extraction ratio: 9-15 MB CSV per orbit for ~25-40k u32 values (~150 KB); subset (every ~8th orbit) needed to keep download ~3-4 GB. Periodic mass-cycle motif plus heavy tail should differ from existing u32 counts, but Strict v2 is unverified. Builder must confirm 'multiplier' does not switch gain mid-file (probe showed multiplier=2 throughout) and that 'counts' is always integral. Mass codes >150 (162,166,178,...,344) appear — likely background/special channels; keep as part of native cycle or document.
- Probe evidence: Directory listings live (l1b/2013..2025). One-byte range GET -L on an osnb CSV returned 206; HEAD Content-Length 14,435,323. Inventory CSV counts 2,468 osnb and 16,010 osion products. Range GET of 600 KB from mid-file (1,638 rows): counts min 0, max 336,697, 4.2% zeros, 12% >65535; focus_mode csn 932 / osnb 706, multiplier=2, quality TSU; sequence e.g. [38, 6669, 21542, 103, 45845, 228630, 1162, 41613, ...].

Proposed by the autocollect scout on 2026-12-15 (transcript `.data/pipeline/logs/scout_32bit/scout.20261215_225840_360985.jsonl`).
