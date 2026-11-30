# NOAA NCEI International Tree-Ring Data Bank (ITRDB) Raw Total Ring-Width Measurements, USA Sites, 0.001-mm-Precision Tucson Files, Native Integer Micrometres as UInt16

- Candidate id: `ncei_itrdb_tree_ring_width_um_u16`
- Width: uint16
- Quantity: Annual tree-ring (total ring) width of individual tree cores/radii, in micrometres (0.001 mm integer units of the Tucson decadal format, files terminated with -9999 end-of-series markers)
- Source: https://www.ncei.noaa.gov/pub/data/paleo/treering/measurements/
- Resources: https://www.ncei.noaa.gov/pub/data/paleo/treering/measurements/northamerica/usa/, https://www.ncei.noaa.gov/pub/data/paleo/treering/measurements/northamerica/usa/ak091.rwl, https://www.ncei.noaa.gov/pub/data/paleo/treering/measurements/readme_measurements.txt, https://www.ncei.noaa.gov/pub/data/paleo/treering/measurements/europe/
- License: CC0 1.0 (US Government NOAA/WDS Paleoclimatology; citation requested, no use restrictions)
- License evidence: https://catalog.data.gov/dataset/noaa-wds-paleoclimatology-jacoby-big-bend-lake-pcgl-itrdb-ak078
- License quote: data.gov record for ITRDB study AK078: License: "https://creativecommons.org/publicdomain/zero/1.0/". The NCEI ISO metadata (geoportal noaa-tree-3264) lists only a citation request ('Please cite original publication, online resource, dataset and publication DOIs...') and liability disclaimers, with access constraint 'otherRestrictions None'.
- Natural record: One ITRDB site measurement file (<site>.rwl): all measured series of one site, published as one study with its own NOAA landing page. Values are emitted in file order, series by series, with the 6-digit Tucson end markers (-9999) removed. Individual series are 100-500 rings, so the per-file record is the publication unit.
- Estimated samples: 1,250
- Estimated primary values: 12,000,000
- Estimated download bytes: 176,000,000
- Estimated primary bytes: 24,000,000
- Decode path: Pure-stdlib text parsing of fixed-width Tucson decadal format: 8-char series id + 4-char decade year + up to ten 6-char integer fields. Keep only files with total-ring-width names matching ^[a-z]+[0-9]+\.rwl$ (skip e/l/x/n/i/t suffix variants and -noaa.txt templates) whose end markers are all -9999 (0.001 mm) and none are 999 (0.01 mm), so the scale is homogeneous. Drop the end markers; reject files with negative values or values >65535 (max seen 53159); store as little-endian uint16.
- Novelty kind: new_modality
- Measurement type: tree_ring_width
- Instrument line: Velmex/LINTAB incremental measuring stage (ITRDB contributor measurements)
- Archive collection: noaa_ncei_paleo_itrdb
- Novelty evidence: novelty.py --url .../paleo/treering/measurements/ --terms tree ring itrdb rwl matched nothing relevant (only incidental 'tree'/'ring' word hits in unrelated recipes). --type tree_ring_width --archive noaa_ncei_paleo: 0 same type, 0 same archive. No 'treering/itrdb/paleo' in attempts/dataset_status.tsv or pipeline/candidates.tsv. Dendrochronology is absent from the vocabulary. This is a forestry biological-growth series: autocorrelated, heteroscedastic, age-trend decay, many short series per file.
- Homogeneity: One quantity, one unit (µm integer), one measurement process (incremental core measurement on a measuring stage), one file format. The precision filter keeps only 0.001-mm files: in a 31-file USA sample, 16 were -9999 (µm) files and 14 were 999 (0.01-mm) files, plus one mixed file (ia044) that must be excluded. Density (n/x), earlywood (e) and latewood (l) files are excluded. Species and sites vary, but unit and scale do not.
- Risks: (1) Natural-record argument: single series (~100-500 values) are below the 1,000-value median floor, so the recipe relies on the site file (one ITRDB study) as the natural record. The judge may challenge this under rule 8. (2) Many small HTTP requests (~2,572 files) are needed to find the µm files; precision is only known after download. (3) Some legacy files have quirks: 7-char ids that shift columns, mixed markers. The parser must validate and skip bad files. (4) The 0.01-mm files (values mostly <256) must stay out, or the width becomes hollow. (5) Volume is modest (~24 MB primary for USA). Adding europe/ (1,962 files, 79 MB) and other regions can raise it if wanted.
- Probe evidence: USA directory listing 200: 2,572 total-width .rwl files, 176.3 MB total, median 44 KB. Europe listing: 1,962 files, 79.0 MB. One-byte range GET on ak091.rwl returned 206. Fetched 31 sample files (~1.4 MB) to /tmp: µm files hold 1,118-36,819 values each (e.g. ak091 29,916 values, max 4,789; mo077 36,819 values, max 53,159; ca606 15,202 values), with 72-100% of values >255 and minimum 0. Tucson parse works with the stdlib.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_16bit/scout.20261130_021256_682690.jsonl`).
