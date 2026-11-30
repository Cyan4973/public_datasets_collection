# LRO Diviner EDR thermopile detector counts uint16 development

## Outcome

Accepted `nasa_pds_lro_diviner_edr_detector_counts_u16` from the NASA PDS
Geosciences Node collection `LRO-L-DLRE-2-EDR-V1.0` (`lrodlr_0001`, data_raw1).

This is the first Diviner Lunar Radiometer Experiment family in the corpus. It
holds raw, uncalibrated 16-bit ADC words of the 189 thermopile detectors
(9 channels × 21 detectors), one frame every 0.128 s sounding. The only other
LRO family, `nasa_pds_lola_rdr_spot_radius_range_i32`, holds laser-altimeter
radius/range in mm from a different instrument and product. The thermal-IR
families already in the corpus (ASTER TIR, GOES ABI, THEMIS mosaics, FLIR) are
imaged DN rasters. This family is a non-imaging multi-detector radiometer
sounding stream with calibration looks embedded in the native sequence.

## Source and rights

- Source: `https://pds-geosciences.wustl.edu/lro/lro-l-dlre-2-edr-v1/lrodlr_0001/`
- Products: 24 hourly `YYYYMMDDHH_edr.tab` tables of 2012 plus PDS3 labels.
  - Each table's size and MD5 are pinned from the collection list
    `lrodlr_0001_260915.md5`, and every table is fully parsed before acceptance.
  - `label/dlre_edr.fmt` is SHA-256 pinned (`26319ee9…d5a7`, 100,088 bytes).
- Download: 1,793,163,792 bytes (tables 1,792,991,232).
- Rights: NASA SMD science-information policy ("information produced from
  SMD-funded scientific research activities be made publicly available";
  "Mission data are released as soon as possible").
  - The data are a NASA mission archive served anonymously by PDS.
  - The bundle readme, the labels and the fmt file state no use restriction.
  - Same basis as the accepted LOLA RDR and ChemCam LIBS EDR recipes from the
    same host.

## Shape and conversion

- Natural record: one hourly EDR table, the PDS product granularity.
  - Each holds 28,112 or 28,128 contiguous soundings spanning about 3,600 s.
  - Samples are not tiled or concatenated.
- Selection: day 05 at hour 2m−2 and day 20 at hour (2m+11) mod 24 for each
  month m of 2012. The hour of day therefore covers all 24 hours, which
  spreads orbit phase and lunar local time.
- Columns: the 189 detector columns `A1_01..B3_21` are located by NAME,
  START_BYTE and BYTES in `DLRE_EDR.FMT`.
  - The build checks them against the table's own heading line.
  - Each 5-byte ASCII integer is packed as little-endian uint16 with no
    rescaling.
  - Layout is row-major `[sounding, 189]`, the native frame interleave.
- Missing values:
  - Rows with Q 2..9 are dropped and counted; none occurred.
  - In a kept row, any `-9999`, blank, non-integer or value above 65535 is
    fatal.
- Excluded: the 94 time and housekeeping columns, including the sparse
  packet-level MODE hex string.
- Auxiliary series: SCLK as float64, one value per kept sounding (5,399,808
  bytes). It does not count toward acceptance.

## Accepted output

- Primary samples: 24
- Soundings: 674,976 (dropped bad-Q rows: 0)
- Primary values: 127,570,464
- Primary bytes: 255,140,928
- Sample size: 5,312,736 or 5,316,192 values (10.63 MB), median 5,316,192
- Value range: 15,137 .. 46,263
- Distinct levels per channel across all samples: A1 23,887, A2 7,137,
  A3 5,378, A4 2,631, A5 2,637, A6 7,966, B1 5,040, B2 1,313, B3 505
- Lowest distinct-level count in any single sample: A1 3,780, A2 1,082,
  A3 1,421, A4 778, A5 803, A6 3,296, B1 3,101, B2 957, B3 351
- Largest single-value share in any sample: ≤ 0.41%
- zlsim breadth: OK, nearest `downstream:aswf_openexr_rgb_half_f16` at 0.0822

## Judge checks

- `gate.py`: PASS with no warnings (median 5,316,192 values, width 16).
- `verify.sh`: re-run by the judge, exit 0.
  - It re-derives every sample by a separate comma-split / heading-name route
    and compares bytes.
  - It also checks the MD5 pins, the index fields and the manifest totals.
- Build isolation: `build.sh`, `diviner_edr.py build` and `verify_samples.py`
  contain no network calls (grep for curl, http, urllib, socket).
  - No credentials appear in any script.
  - The download log shows 24/24 tables passing size, MD5 and full-parse
    checks.
- Byte inspection, using stdlib `array`/`struct` from `/tmp/autocollect/<id>/`:
  - Per-channel means sit at distinct DC levels.
  - Standard deviations range from about 50 counts (B3) to about 4,800 counts
    (A1 on dayside hours), and the median lag-1 |delta| is 2–24 counts.
  - The LSB is 50/50, so the width is honest and not widened.
  - All rows are unique, with no consecutive duplicate frames and no sampled
    cross-sample duplicates.
  - SCLK steps are 0.128 s (occasionally 0.129 s), and each sample spans
    3,598–3,600 s.
- Raw spot check: the judge hand-parsed rows 0, 12345 and 28111 of
  `2012092005_edr.tab`, and all three match the sample bytes exactly.
  - The label's `LRO:Ax_CHANNEL_MIN/MAX_VALUE` agree with the emitted range
    (for example, A2 min 15,137).
- Novelty:
  - `novelty.py --url`: same host only, other instruments.
  - `--terms Diviner DLRE thermopile`: no family.
  - `--type/--instrument/--archive`: 0 members each.
  - Labelled `new_source`, not `new_modality`, because thermal-IR DN raster
    families exist at 8 and 16 bits.
- Homogeneity:
  - One instrument, one product version (software 1.8), one ADC unit, one
    frame layout and one cadence.
  - Calibration looks (space, blackbody, solar target) are part of the same
    native detector stream.
- Volume: 255 MB primary is above the ~100 MB downstream target, and 24
  samples is in the acceptable band. The ~7× ASCII download overhead is
  tolerable because no binary EDR exists and the kept signal is large.
