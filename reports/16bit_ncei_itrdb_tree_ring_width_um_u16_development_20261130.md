# NOAA NCEI ITRDB raw total ring-width uint16 development

## Outcome

Accepted `ncei_itrdb_tree_ring_width_um_u16` after one repair cycle. It holds raw annual total ring widths of tree cores and radii from the International Tree-Ring Data Bank (ITRDB), archived by the NOAA NCEI World Data Service for Paleoclimatology. Values are native integer micrometres (0.001 mm) stored as little-endian `uint16`, one sample per ITRDB site measurement file.

This is the first dendrochronological material in the corpus at any width. Nothing comparable exists locally, in the registry or downstream; the only nearby recipe is a staging 10-minute point-dendrometer stem-radius float32 series, which is a different instrument and quantity.

## Source and rights

- Archive: <https://www.ncei.noaa.gov/pub/data/paleo/treering/measurements/>, ten regional directories (africa, asia, atlantic, australia, centralamerica, europe, southamerica, northamerica/canada, northamerica/mexico, northamerica/usa).
- Pin: 6,635 plain total-ring-width files (`^[a-z]+[0-9]+\.rwl$`), 404,169,894 bytes, with exact listing sizes. The pin also carries three NCEI paleo-search study metadata columns: `study_code`, `data_license_url` and `declared_variable`. NCEI publishes no checksums, so download.sh records the SHA-256 of every file.
- License, per study:
  - 18 kept files come from studies declaring CC0 1.0 and 22 from studies declaring CC BY 4.0. No kept study declares any other license.
  - The other 1,854 kept files come from studies with no per-study `dataLicenseUrl`. For these, the catalog.data.gov records published by NOAA NCEI show the license `https://creativecommons.org/publicdomain/zero/1.0/`; NCEI ISO metadata lists only a citation request and liability disclaimers.
  - NCEI's ITRDB contribution guide offers only CC0 (required for federal datasets) or CC BY 4.0.
- Manifest spdx: `CC0-1.0 OR CC-BY-4.0`. Each index row carries `source_url`, `study_code`, `data_license_url`, `license_spdx` and `license_basis`, so attribution and citation travel with each sample.

## Shape and conversion

- Natural record: one ITRDB site `.rwl` file, which is one study with one landing page and one DOI. Its cores are cross-dated together. Series are emitted in file order, each in calendar order, with the `-9999` end markers removed and zero widths (absent rings) kept.
- Auxiliary: an int32 `(start_year, ring_count)` series layout that preserves series boundaries. It does not count toward acceptance.
- Strict Tucson parse: format defects, negative placeholders, year discontinuities or values above 65,535 reject the whole file (883 files).
- Precision filter: a file is kept only if every series ends with `-9999`. All-999 files (0.01 mm, 3,738) and mixed-marker files (65) are excluded, not rescaled.
- Metadata filters:
  - Files no study lists are excluded as `no_metadata` (9). Eight of the nine are data-identical to kept files filed in another directory.
  - Files whose declared variable is not exactly `physical property>width>total ring width` are excluded as `declared_not_trw` (10): cana650-652, declared latewood density, and seven files with no declared variable.
  - Files under a disallowed license are excluded as `license_other` (0).
- Plausibility screens:
  - Site median below 100 µm: `suspect_scale` (6).
  - Median per-series CV below 0.20: `suspect_quantity` (3). These are or136 (a blue-intensity copy), russ239 and russ210.
- Dedup:
  - Exact payload duplicates: 6.
  - Subset or update studies, where at least 80% of a file's series of 20 or more rings already appear in a larger kept file: 21.

## Accepted output

- Pinned files classified: 6,635
- Kept site files: 1,894 (usa 921, canada 362, asia 224, europe 194, mexico 82, southamerica 72, australia 29, africa 6, centralamerica 4)
- Primary values: 16,171,698
- Primary bytes: 32,343,396
- Minimum sample: 76 values
- Median sample: 5,437 values
- Maximum sample: 442,586 values
- Share of values above 255: 80.6%
- Series: 83,328 (1 to 649 per file)
- Auxiliary layout: 166,656 int32 values, 666,624 bytes
- Resolution lattice: 1,644 files at 1 µm, 135 at 10 µm, 14 at 5 µm and 101 at 2 µm. All are in micrometres and kept native.
- Aggregate SHA-256 of the primary samples in index order: `0a0957dd63c91cccfa888b2cb0d0ed272203cebd3d8ba49069e12e59ca09016e`
- zlsim: OK. Nearest family is `downstream:uniprot_length_u16` at distance 0.0899, mode share 0.0143.

## Judge checks

- **Gate and verify:** `gate.py` PASS with no warnings. `verify.sh` re-run by the judge: "verify ok", 0 errors, 62 s.
- **Local-only build:** build.sh and verify.sh touch only `.data/downloads`. An offline `dl_helper.py plan` reports 0 pending files. The pin totals equal download.sh `EXPECTED_*` and the download_manifest total, and size drift is empty.
- **Decode:** the judge's own fixed-width decoder matches the stored samples exactly for 12 random kept files, including layout series counts.
- **Repair targets:** cana650-652 are `declared_not_trw`. or136, russ239 and russ210 are `suspect_quantity`. All 13 expected subset cases are `near_duplicate`. The lowest kept CV is 0.2423, against at most 0.147 for the excluded files.
- **Cross-file duplication:** down from 1.6% to 0.27% of values (216 shared long series). No kept file has 80% or more of its series in a larger kept file.
- **Distributions:**
  - Per-file medians are unimodal from 105 to 8,248 µm with no 0.01-mm cluster.
  - Zeros are 0.26% of values, at most 9.2% in one file; there are no fill warnings.
  - Two native upstream quirks are kept, together a negligible share: isolated single-value typos such as mt123 (max 61,227), and 4 of 75 series in can765 at roughly 15-39x the file median (about 1,240 values, 0.008%).
- **Rights:** the judge decompressed the contribution-guide PDF and confirmed the CC0 / CC BY 4.0 sentence verbatim. The judge opened catalog.data.gov records for AK078, BRIT099 (European, contributed 2025, no per-study license) and NEPA006 (Nepal, 2002); all three show CC0 with publisher NOAA NCEI. The BRIT099 ISO metadata has only a citation request and disclaimers. There are no credentials in any script and no personal data in the samples.
- **Novelty:** `novelty.py` on the URL, terms, type, instrument and archive finds no tree-ring material in `datasets/`, staging (other than this candidate), the registry, the ledger or downstream.
