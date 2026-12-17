# PRIDE PXD073787 timsTOF SCP MS1 peak-intensity uint16 development

## Outcome

Accepted `pride_pxd073787_timstof_scp_ms1_peak_intensity_u16`. It holds the raw per-peak detector intensities of MS1 trapped-ion-mobility frames from all 16 Bruker timsTOF SCP DDA-PASEF raw runs of PRIDE project PXD073787 (Nigerian *Bitis arietans* and *Naja nigricollis* venom digests, 20 ng on an MClassChip).

It complements the accepted `pride_pxd087434_timstof_ms1_tof_index_u32`, which differs in project, instrument (timsTOF Pro) and quantity: it takes the TOF digitizer index and explicitly excludes intensities. This recipe takes the intensity member of each (TOF, intensity) pair, at the narrowest lossless width. The only other 16-bit `mass_spectrum_ion_abundance` family (`metabolights_mtbls13943_agilent_gcms_abundance_codes_u16`) holds packed GC-MS mantissa/exponent codes rather than raw TOF counts. Novelty kind: new content in a known modality.

## Source and rights

- Source: PRIDE Archive PXD073787, 16 RAW `.d.zip` runs `250630_MClassChip_Nigeria_{A1,A2,B1,B2}-{1..4}_20ng_01_1_1_{7571..7586}`. They are served over plain http from `http://ftp.pride.ebi.ac.uk/pride/data/archive/2026/06/PXD073787/`.
- Zip total: 4,476,854,895 bytes. Only the `analysis.tdf` and `analysis.tdf_bin` DEFLATE members are streamed (4,330,440,208 bytes); the zips are never stored.
- Integrity: PRIDE publishes no checksums, so `scripts/runs.tsv` pins the zip sizes and the member offsets, sizes and CRC32s, all read from the central directories. The inflated members are CRC-checked in full.
- License: CC0. The PRIDE v3 project record says `"license": "Creative Commons Public Domain (CC0)"` and gives the instrument as MS:1003231 timsTOF SCP. `download.sh` re-checks the license, the accession, the instrument and the RAW file list on every run.

## Shape and conversion

- Natural record: one MS1 TIMS frame (MsMsType 0), a ~100 ms ion-mobility ramp of 1,377 scans.
- Selection: 256 frames per run, nearest to evenly spaced retention-time targets over the run's non-empty MS1 frames.
- Decode path:
  1. Read `blob = tdf_bin[TimsId : TimsId + u32 size]`.
  2. zstd-decompress `blob[8:]`.
  3. Undo the 4-plane byte shuffle into LE uint32 words `w`.
  4. Take `intensity_j = w[1377 + 1 + 2j]` in native scan-major order.
  5. Write the values as LE uint16.
- Alignment checks:
  - the peak count must equal `Frames.NumPeaks`;
  - TOF deltas must be positive and their running sums below 396,769;
  - there must be no zero intensities.
- Lossless-width proof, per run:
  - `k = ΣSummedIntensities / Σraw` comes out at 0.666738 in all 16 runs.
  - That k explains every selected frame's SummedIntensities (within 1e-4) and MaxIntensity (within 1e-3).
  - `(MaxIntensity·(1+1e-3)+1)/k < 65536` holds for **every** MS1 frame of the run. The worst bound is 31,298, in B1-2, B2-2 and B2-3. Nothing is clipped or skipped.
- Excluded: MS2 PASEF frames (MsMsType 8), TOF indices, and scan numbers.

## Accepted output

- Series: `ms1_frame_peak_intensity_u16` (primary, native_numeric, uint16 LE)
- Samples: 4,096 (16 runs × 256 frames)
- Values: 72,523,869
- Bytes: 145,047,738
- Values per sample: minimum 1, median 11,938, maximum 144,440. 438 samples have fewer than 1,000 values; these are LC void and wash frames, kept on purpose.
- Value range: 9–27,120, with 5,378 distinct values.
- Share of values above 255: 4.50%; above 1,023: 1.00%; above 16,383: 0.004%.
- Most frequent value: 9, at 1.6%.
- Strict v2: OK. best_bf 2.0153, top op `zl.entropy`, gap_pct −1.16, nearest fdist 0.1782 (against `loc_item_date_year_u16`, not a clone). No redundant or sibling series, and no fill or interleave warnings.

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh`: re-run by me, exit 0. It re-decodes every frame independently and byte-compares it, and re-derives k and the overflow bound.
- `build.sh` and `verify.sh` read only local files (`analysis.tdf`, the kept blobs, `extract_ok.json`). The scripts contain no network calls and no credentials.
- Download log: all 16 runs passed the GlobalMetadata pins and the member CRC32 checks. Stream restarts were validated against the 206 status and the Content-Range start.
- Bytes:
  - Ten samples inspected with `array('H')`: per-frame entropy 6.8–8.2 bits, heavy tail, floor at 9.
  - No duplicate sample hashes.
  - My own decode of frame 18805 (unshuffle and TOF reconstruction) matched the sample exactly. TOF values were 70k–259k, inside the digitizer range. sum·k matched SummedIntensities (24,224.6 vs 24,225) and max·k matched MaxIntensity (556.06 vs 556).
  - Recurring high values (22,932 and 26,334) all come from one elution-apex frame repeated across the six replicate B runs. They look like discrete detector levels on an abundant ion, not an artifact.
- Rights: I fetched the live PRIDE v3 record myself; it says CC0 and timsTOF SCP. No personal data.
- Novelty:
  - `novelty.py --terms` matched PXD073787 only in this staging recipe. `--type` found one 16-bit abundance family (GC-MS codes). The downstream 16-bit lists contain no mass-spectrometry family.
  - `novelty.py --url` crashes on another recipe's malformed URL ('Invalid IPv6 URL'). That is a tool bug to fix separately. I grepped `datasets/`, `staging/` and `attempts/` instead: no other recipe uses PXD073787.
