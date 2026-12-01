# Stardust CIDA dust-impact TOF traces uint8 development

## Outcome

Accepted `nasa_pds_stardust_cida_dust_tof_spectra_u8`: native 8-bit analog-to-digital (AD) traces from the Stardust Cometary and Interstellar Dust Analyzer (CIDA). CIDA is an impact-ionization reflectron time-of-flight (TOF) mass spectrometer. The recipe covers every science Experiment Data Frame (EDF) the instrument returned, across both PDS archive volumes. No accepted family holds impact-ionization or TOF spectrometer traces at any width. Digitized detector-pulse traces already exist as a modality (lidar full waveform u8, PMT waveform u16, Auger FADC f32, oscilloscope traces), so the novelty is a new quantity, not a new modality. zlsim breadth: OK, with nearest distances of 0.077-0.102.

## Source and rights

- NASA PDS Small Bodies Node, whole-volume tarballs:
  - `sdu-c_d-cida-1-edf_hk-v1.0/DOWNLOAD/sdcida_0001.tgz`: 8,930,275 B, MD5 `510685b35f651c05b0178de688ea5277`. CIDA-1, 1999-2004 cruise and the 81P/Wild 2 flyby.
  - `sdu-c_d-cida-2_3-next-tempel1-v1.0/DOWNLOAD/sdcida_0002.tgz`: 51,526,723 B, MD5 `a5ab16b1b258c03df48b4536bd7f14d9`. Stardust-NExT, 2005-2011 cruise and the 9P/Tempel 1 flyby.
- Both tarballs are cross-checked against the volumes' own `DOWNLOAD/MD5SUM` files.
- Each volume's `index/index.{tab,lbl}` is also fetched (780,101 B together) to select the science EDFs.
- Total download: 61,237,199 bytes.
- License: CC0 1.0 through the NASA science data license page (science.data.nasa.gov/about/license). Unless a data file is marked with a restrictive notice or license, data from a NASA-led mission are Creative Commons Zero. Stardust and NExT are JPL-led Discovery missions. No data product, catalog, readme or errata file in either volume carries a restrictive notice.
- The German-built instrument (Kissel, MPE) follows the precedent of the accepted SHARAD and ChemCam PDS recipes. Cite both data set citations in the manifest.

## Shape and conversion

- **Natural record:** one science EDF (one impact or trigger event). Each active AD column becomes one sample, one byte per code, values unchanged.
- **Selection:** index TARGET_NAME must be `81P/WILD 2 (1978 A2)`, `9P/TEMPEL 1 (1867 G1)` or `INTERSTELLAR PARTICLES`. The 1,047 NON SCIENCE frames (test, reboot, noise), CALIB frames and housekeeping are excluded.
- **Series:** five per-channel series:
  - `cida_high_straight_u8`: CIDA-1 HIGH_DIRECT / NExT HIGH_STRAIGHT.
  - `cida_high_delayed_u8`: HIGH_DELAYED.
  - `cida_low_straight_u8`: LOW_DIRECT / LOW_STRAIGHT.
  - `cida_low_delayed_u8`: LOW_DELAYED.
  - `cida_target_u8`: the half-rate impact-plate signal.
- **Target channel:** the target signal is multiplexed into rows 0-4095 of a low-gain column.
  - NExT archivists moved it into a TARGET column, documented in cida_event.fmt.
  - CIDA-1 predates that convention. The recipe applies the same split when header FDAQ_TARGET = 1 (true for all 76 events). The carrier is LOW_DELAYED when that channel is active (62 events), otherwise LOW_DIRECT (14 events).
  - A 30 DN median check calibrated on the NExT split guards against mis-splitting: NExT TARGET halves have medians of 34 DN or more, non-carrier low-gain first halves 15 DN or less.
  - On NExT, the same carrier rule agrees with the archive's own split in 117 of 117 events.
- **Missing values:** -1 is removed only as whole inactive columns or the documented 4096-row blocks, and is never written as 255.
- **Dropped traces:**
  - inactive channels: CIDA-1 constant zero, 14-15 per channel; NExT all -1, 35-40 per channel;
  - near-constant traces (mode share above 0.95): 2, in low_delayed.
- **Calibration staircase:** every trace carries the onboard FDAQ calibration staircase (header FDAQ_AUTOCAL) at rows ~7300-7860. It is real AD output and kept as recorded.
- **Quiet traces:** per the dataset.cat, science events "may or may not contain spectra resulting from actual particle hits". About 35% of high-gain and 57% of low-gain traces show only the resting baseline plus the staircase, mostly in NExT. They remain as the archive's science set.

## Accepted output

| series | samples | bytes | sample lengths |
|---|---|---|---|
| cida_high_straight_u8 | 138 | 1,130,496 | 8192 |
| cida_high_delayed_u8 | 144 | 1,179,648 | 8192 |
| cida_low_straight_u8 | 138 | 929,792 | 89 x 8192, 49 x 4096 |
| cida_low_delayed_u8 | 142 | 581,632 | 4096 |
| cida_target_u8 | 193 | 790,528 | 4096 |

- Events: 193. CIDA-1: 31 Wild 2 + 45 interstellar. NExT: 80 Tempel 1 + 37 interstellar.
- Primary samples: 755.
- Primary values and bytes: 4,612,096.
- Median sample: 4,096 values.
- Gain-channel baseline: 15-16 DN. Target baseline: 31-230 DN, mostly 120-130.
- Per-sample median H0: 1.6-4.0 bits. Median zlib ratio: 0.13-0.32.

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh`, which I ran: verify ok. All 755 samples were re-derived by an independent fixed-width parser and byte-compared. The NExT calibration measured target minimum 34 against low-gain maximum 15, and the carrier rule agreed in 117/117 events.
- My own parser matched every sample of CIDA-1 `t20010309063537a` (including the carrier split) and NExT `t20110215043900a` byte for byte.
- Byte statistics over all samples:
  - baselines are consistent across volumes and ion modes;
  - 255 appears only as saturation (4 low_delayed, 7 target samples);
  - no exact duplicates; nearest-neighbour similarity is explained by the shared baseline and staircase.
- The staircase source was confirmed in the archive's cida_header.fmt (FDAQ_AUTOCAL).
- The three narrow-threshold CIDA-1 target halves match the shapes of NExT archive-split TARGET traces (T20080219143548A, T20110215044521A).
- Rights:
  - license page fetched and quoted above;
  - all 3,028 files in both tarballs scanned: no restrictive notice on data;
  - no credentials in any script.
- Novelty: novelty.py `--url`, `--terms`, `--vocabulary` and `--type/--instrument/--archive` all show no comparable family. The card's new_modality was relabelled to new_quantity.
- Fill warnings on high_delayed and low_delayed are justified: the dominant value is the amplifiers' resting level, not a sentinel. Per-sample mode share is at most 0.85.
- Minor non-blocking nits:
  - the download.sh header comment says 780,201 B of index files; the actual total is 780,101;
  - the README's probe-stage mode-share range (0.04-0.80) is slightly below the realized maximum of 0.85.
