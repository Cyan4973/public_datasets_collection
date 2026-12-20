# Scania Component X ECU histogram variable 397 counters (uint32): development report

## Outcome

`snd_scania_componentx_hist397_counts_u32` is accepted.

- **What it is:** onboard operational-data histogram counters from a fleet of Scania heavy trucks.
- **Variable:** 397, the widest anonymized histogram in the dataset, with 36 bins.
- **One sample:** one vehicle's full readout history, written readout-major and bin-minor as native little-endian uint32 lifetime counts.
- **Novelty:** this is a new source at 32 bits. It is not a new modality: vehicle telemetry channels, scalar odometer readings (`dvsa_mot_test_odometer_mileage_u32`) and lifetime counters (`backblaze_drivestats_seagate_smart_lba_counters_u64`) already exist. No local, registry, ledger or downstream entry references Scania, Component X or researchdata.se.

## Source and rights

- **Source:** Swedish National Data Service (researchdata.se) dataset 2024-34 version 3, published 2025-04-09, status COMPLETED, DOI 10.5878/bnh5-ka77. Publisher: Scania CV AB.
- **Files:** three pinned operational-readout CSVs, 1,649,700,296 B in total:
  - `train_operational_readouts.csv`: 1,219,209,878 B, sha256 `e01cb0bd…3c715`
  - `validation_operational_readouts.csv`: 215,593,159 B, sha256 `1e1597ee…809af`
  - `test_operational_readouts.csv`: 214,897,259 B, sha256 `81f2709c…15ba1`
- **License:** CC BY 4.0. The landing page states "License: Creative Commons Attribution 4.0 International (CC BY 4.0)", "Data contains personal data: No" and "Access level: Data are openly accessible". Its JSON-LD license is https://creativecommons.org/licenses/by/4.0/. All three pinned sha256 values appear on the page.
- **Access:** anonymous HTTPS through api.researchdata.se, which redirects to scania.open.care.snd.se. Downloads resume with `curl -C -` and are checked for size, sha256 and header schema.

## Shape and conversion

- **Columns:** `397_0..397_35` are located by header name in the 107-column schema.
- **Values:** each cell is printed as an integer-valued decimal (`7413813.0`). The build checks it is integral and inside [0, 2^32), then stores it unchanged as uint32.
- **No transformation:** no delta coding, de-cumulation, normalization or bin reordering. Readouts keep their published `time_step` order: 0 vehicles were re-sorted and 0 vehicle blocks were non-contiguous.
- **Missing values:** a row with any empty 397 cell is dropped whole. This removed 610, 110 and 115 rows in train, validation and test, and every one had all 36 cells empty.
- **Overflow:** a vehicle with any value of 2^32 or more is excluded whole, with no clamping:
  - train vehicle 613 has a persistent single-bin glitch, jumping from 2.3e7 to 3.4e10 at time_step 275.8;
  - test vehicle 32904 has 3 rows up to 1.37e10.
- **Bin geometry:** the 36 bins behave as a flattened 6×6 joint occupancy histogram. In the last readout, columns 0–2 dominate every 6-bin row and the mass decays smoothly down the rows. It is one count quantity on a 2-D grid, so the published order is kept.
- **Cumulative structure:** the counters are lifetime totals, with 0 decreasing transitions in 53,357,112. Readouts are sparse and irregular, a median of about 4.8 time units apart, and the increments carry real entropy.

## Accepted output

- **Samples:** 33,639 (train 23,549, validation 5,046, test 5,044). Vehicle ids do not overlap between splits.
- **Primary values:** 54,568,116
- **Primary bytes:** 218,272,464
- **Sample length:** min 36, median 1,476, max 10,908 values. The median readout count is 43 in train and 34 in validation and test.
- **Value range:** max 1,446,485,315; 64.3 % of values ≥ 2^16, 2.9 % ≥ 2^24, 0.45 % zero.
- **Distinct sample hashes:** 33,639
- **Strict v2:** verdict OK, best_bf 1.566 (`zl.sparse_num`), Transformer gap 0.0 %. The nearest family is nd:h1__collection2._0.rend at fdist 0.1587. There are no redundant series, no sibling clones and no fill warnings.

## Judge checks

- **gate.py:** PASS with no warnings.
- **verify.sh:** run by me, exit 0 in 36.7 s, with the full source re-hash (`SKIP_SOURCE_SHA` unset). It re-derives every sample independently (line split + Decimal) and byte-compares all 33,639.
- **Source pins:** I re-ran `sha256sum` on all three CSVs; all match `sources.tsv` and the landing page.
- **Independent spot check:** I parsed 14 complete validation vehicles from a mid-file offset of the CSV myself. All 14 match their `.bin` files exactly.
- **Bytes:** I printed first and last readouts as 6×6 grids for 8 samples across the three splits. I found 0 duplicate readout rows among 1,515,781 and 0 shared first readouts across samples.
- **Cumulative concern, measured:** on 300 random samples, lzma gives 1.666× on raw data and only 1.877× after lag-36 de-cumulation. Increments have a median bit length of 13 and a p90 of 18, and only 5.9 % are zero. This is unlike the JHU dense-curve case, and it matches the accepted cumulative-counter precedents (Backblaze SMART, ORFEO bytes_recv).
- **Lag-6 interleave advisory:** verified as grid geometry, not multi-component interleaving. The mean bin-share surface is smooth in both grid directions and all cells hold the same count quantity.
- **Rights:** I fetched the v3 landing page myself and found the license, "personal data: No" and open-access text. No script contains credential patterns, and build and verify make no network calls.
- **Novelty:** `novelty.py` was run with the bare host and with the terms scania, component x, componentx, operational_readouts, researchdata and bnh5-ka77. There were no URL matches and only unrelated term hits. The `--type`, `--instrument` and `--archive` queries returned 0 matches each. `--url` with full https URLs crashes on a malformed URL in another manifest (a known tool bug), so I grepped `datasets/`, `staging/` and `attempts/` directly instead.
