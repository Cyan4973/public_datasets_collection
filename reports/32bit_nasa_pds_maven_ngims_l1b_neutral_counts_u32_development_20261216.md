# MAVEN NGIMS L1B neutral-mode raw detector counts uint32 development

## Outcome

Accepted `nasa_pds_maven_ngims_l1b_neutral_counts_u32`. It holds the raw pulse-counting detector counts of the MAVEN Neutral Gas and Ion Mass Spectrometer (NGIMS, NASA GSFC quadrupole mass spectrometer), recorded during neutral-mode periapsis passes through the Mars upper atmosphere.

This is the first planetary mass-spectrometer scan-count family in the corpus at any width. Mass spectrometry already appears at other widths: Agilent GC-MS abundance codes u16, Stardust CIDA TOF traces u8, and maXis centroid m/z f64. So this is a new source and instrument line, not a new modality. The only other MAVEN recipe, `pds_ppi_maven_rose_tnf_carrier_frequency_observable_f64`, is a radio-science f64 series from a different instrument.

## Source and rights

- Source: NASA PDS Atmospheres Node, `https://atmos.nmsu.edu/PDS/data/PDS4/MAVEN/ngims_bundle/l1b/`, bundle `urn:nasa:pds:maven_ngims`, l1b collection, products `mvn_ngi_l1b_osnb-<tid>_<date>T<time>_v09_r01.csv` (version 9.1).
- Pinned files: 155 CSV products. `files.tsv` pins the served Content-Length, the label record count, header bytes (276) and start/stop UTC of each. The total is 2,295,736,825 bytes. Source SHA-256s are recorded in the index.
- License: CC0-1.0, under the NASA science data license (`science.data.nasa.gov/about/license`): "Unless the data file is marked with a restrictive notice or license, data that is provided from a NASA-led mission including observations, engineering, calibration, and auxiliary data are licensed as Creative Commons Zero." MAVEN is a NASA Mars Scout mission and NGIMS is built and operated by GSFC. A product label and the bundle readme carry no restrictive notice. Retain the PDS citation (DOI 10.17189/1518931; Mahaffy et al. 2015).

## Shape and conversion

- Natural record: one L1B osnb orbit-pass product, which is about 1.7 h of file time and ~40,000 integration steps.
- Primary series `ngims_l1b_neutral_counts_u32`: the label's field 14, `COUNTS` (ASCII_Integer, unit COUNTS, "Raw counts from instrument uncalibrated").
  - Each value must match `^[0-9]+$` and be at most 2^32-1; it is stored unchanged as little-endian uint32 in source row order.
  - Mass, time stamps, derived rate columns (`cps_*`, `bkgd`), ephemeris and flags are not emitted.
- The instrument steps through its mass table in alternating closed-source (csn, 56.4% of rows) and open-source (osnb, 43.6%) blocks of 30–97 steps.
  - Both block types are kept interleaved as published. They are the same detector, gain and unit, and the interleave is the instrument's own measurement cycle.
- Homogeneity policy: every row of a kept file must be csn|osnb, multiplier 2 and filament 2; a file that breaks this is excluded whole. All 155 files pass, so 0 were excluded.
- Selection: 170 products were picked at evenly spaced positions by TID over the 2,468-product osnb inventory.
  - 15 of them were high-altitude background passes (minimum altitude 4,278–5,822 km). They were found after the first download, by altitude rather than count values, and dropped.
  - These include every pick after 2017-11, when NGIMS periapsis science moved to ion mode.
  - Build and verify fail on any file whose minimum `alt_iau` is 500 km or higher.

## Accepted output

- Primary samples: 155 (6 from 2014, 44 from 2015, 60 from 2016, 45 from 2017; 2014-11-16 to 2017-11-06)
- Primary values: 6,365,297
- Primary bytes: 25,461,188
- Values per sample: minimum 26,137, median 40,556, maximum 43,726
- Periapsis altitude range: 120.3–181.4 km
- Value range 0–423,665: 23.95% zeros, 177,938 values (2.80%) above 65,535, bit lengths spread from 0 to 19
- Blank COUNTS rows: 0. Files excluded by policy: 0
- Download: 2,295,736,825 bytes. The extraction ratio is about 1.1%, but the kept signal is substantial and the static CSV source offers no projection.

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh`: run by the judge and passed. The self-test ran first, then an independent csv-module reparse of all 155 CSVs byte-compared every sample and checked the index, ingest stats and manifest totals. `build.sh` and `verify.sh` make no network calls.
- Bytes:
  - I decoded 7 spread samples and global stats over all 155 with `struct`. The manifest numbers matched exactly: zero fraction, count above 65,535, maximum, and csn share.
  - Sample and source SHA-256s are all distinct.
  - Source rows confirm multiplier 2 and filament 2, csn/osnb blocks, and 0.03/0.06 s steps. `quality` (TSC/TSU) is only an SCLK-correction flag, per the label.
- Outlier: TID 17764 (maximum 6,628) was pointed 28–44° off ram near periapsis, against 0.3° in a normal pass. This is a natural attitude variation of the same quantity. Every other sample peaks between 135k and 414k.
- Rights: I fetched the NASA license page, one product label and the bundle readme. No restrictive notice appears, and no credentials appear in any script.
- Novelty: `novelty.py` with `--url`, `--terms`, `--type/--instrument/--archive` and `--vocabulary` shows no NGIMS or planetary-QMS family anywhere.
- Strict v2: verdict OK. The nearest family is `tr_ood:metadata_count_u32` (fdist 0.380, d_bf 0.061, c_top3 0.107). There are no redundant series, sibling clones, fill warnings or interleave warnings.
- Not done: a full ram-angle survey over all 155 files hit the background time limit and was stopped; the per-sample maxima made it unnecessary.
