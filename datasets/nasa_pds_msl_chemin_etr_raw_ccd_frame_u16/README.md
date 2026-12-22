# MSL Curiosity CheMin ETR raw X-ray CCD frames, native uint16

These are raw, unprocessed readouts of the X-ray CCD of CheMin (Chemistry and
Mineralogy) on the Curiosity rover. They come from the NASA PDS Geosciences
Node data set `MSL-M-CHEMIN-2-EDR-V1.0` (volume `mslcmn_0xxx`), product type
`CHEMIN_ETR` (APID 162, `ChmnTransmitRaw`).

CheMin shines a collimated Co-anode X-ray beam through a vibrating powder cell
onto an e2v CCD-224 (600 x 582) that is read out after short (here 10 s)
integrations in single-photon mode. Normally the instrument FPGA reduces each readout onboard,
into Co-Kalpha photon-count maps (EDA, accepted as
`nasa_pds_msl_chemin_eda_xrd_photon_count_maps_u8`) and energy histograms
(EEA, accepted as `nasa_pds_msl_chemin_eea_energy_histogram_counts_u32`). In
"transmit raw" mode it instead sends stored readouts unchanged. An ETR product
is a PDS3 `TRANSMIT_RAW_TABLE` of 1-20 such frames.

Each sample here is the `SCIENCE_DATA` column of one table row: 582 CCD lines
x 600 samples of 12-bit ADC digital numbers (DN). The frame shows the
cooled-CCD bias pedestal (median about 440-520 DN) with read noise, plus
sparse single-photon X-ray events (diffraction and fluorescence), hot pixels
and cosmic rays, up to 4095. Values are copied unchanged. Only the byte order
changes, from big-endian to little-endian.

## Row layout (CHMN_EDR_TRANSMIT_RAW.FMT)

| bytes | field | emitted |
|---|---|---|
| 0-3 | SCIENCE_FRAME_LENGTH (BE u32, always 698,712) | no |
| 4-7 | SCI_FRM_CONTROL_AND_STATUS (BE u32, always 0x4FA00001) | no |
| 8-11 | SCIENCE_FRAME_DATA_LEN (BE u32, always 698,700) | no |
| 12-311 | HOUSEKEEPING (300 bytes, CHMN_EDR_HOUSEKEEPING.FMT) | no |
| 312-698,711 | SCIENCE_DATA, 349,200 x MSB uint16 | **yes** |
| 698,712-698,715 | SCI_FRAME_CHECKSUM (BE u32) | no |

The scout checked that offset 308 picks up header words (values up to
40,950), while offset 312 gives values of 4095 or less. This matches the
format file's `START_BYTE 313`.

## Selection (bounded subset)

The whole ETR population is 2,741 products holding 14,141 frames (9.88 GB),
which is above the 1 GB cap. The recipe takes 2 frames per sol, spread over
every sol that has an X-ray-on frame. It downloads only those rows with HTTP
byte ranges, so the download (483 MB) stays close to what is kept.

- candidates: every `index/index.tab` row with `PRODUCT_TYPE == CHEMIN_ETR`
  (2,741 rows, 356 sols, sol 12-4926). All 2,741 labels pass strict checks:
  one `TRANSMIT_RAW_TABLE`, `ROW_BYTES 698716`, `RECORD_BYTES = ROWS x
  698716`, `COMPLETE_CHECKSUM_PASS`, and a label MD5 that matches the volume
  manifest. 201 products have `ROWS = 0`.
- discovery read the 312-byte header of all 14,141 rows by byte range. A
  frame is eligible when:
  - the header words are (698712, 0x4FA00001, 698700);
  - the acquisition parameters are nominal: 582 CCD rows read, 10 s
    integration, no onboard thresholding (0/4095). 9 frames fail, 8 of them
    with housekeeping filled with 0xFF00;
  - housekeeping `INSTRUMENT_STATUS` has ANALYSIS_MODE, XRAY_SOURCE_ENABLE_ASSERT,
    XRAY_SOURCE_POWER_MODE and CRYO_COOLER_COOLING_MODE set. 577 frames fail,
    almost all with status `0x8161` (piezo off, X-ray source not enabled):
    frame 0 of an analysis and post-analysis frames. In probes, those frames
    carry 3-5x fewer bright pixels (bias, hot pixels and cosmics only);
  - its housekeeping acquisition key (`TIME`, `RAW_FRAME_NUMBER`) has not
    been seen earlier in (sol, SCLK, product, row) order. 99 frames are
    re-downlinks of stored frames; for example, sol 492 repeats frames of
    sol 489 and sol 1236 repeats sol 1229.
- 13,456 frames on 344 sols are eligible. Sols 12, 84, 301, 1332 and 1505
  have none. Sol 12 is the commissioning sol whose frame has a warm-CCD
  median of about 3,238 DN.
- per sol, eligible frames sorted by (SCLK, row) are taken at positions
  floor((2j+1)n/4), j = 0..1. That gives 688 frames from 377 products, about
  100 per 500 sols up to sol 1500 and 28-88 per 500 sols after that.
- each frame is pinned in `sources.tsv` by product URL, row offset, the
  SHA-256 of its 312-byte header (which contains its unique acquisition time
  and frame number) and its 4-byte checksum word. Each label is pinned by its
  size and volume MD5.

`discover.sh` documents this metadata-only resolution (labels, about 22 MB;
row headers, about 4.4 MB). `download.sh` fetches only what `sources.tsv`
pins.

## Pixel policy (build and verify)

- any value above 4095 is fatal (a misaligned decode);
- a frame is dropped and logged in `filtered/<id>/build_summary.json` when
  its median exceeds 1000 DN (warm CCD), it has fewer than 100 distinct
  values, more than 1% of its pixels sit at 4095, or its SCIENCE_DATA bytes
  equal those of an earlier kept frame.

No frame is patched. The drop set is recomputed by `verify.sh`.

## Homogeneity

One detector, one product type, one acquisition mode (582 rows, 10 s, no
thresholding), one 12-bit code range, X-ray source on. Probed frames from
every sequence class and era (sol 88 to 4566: chmn00111/00113 routine
analyses, dense chmn1153x ETR campaigns of sols 2199-3160, early chmn12xxx
analyses) share one regime: median 439-517 DN, 1st percentile 417-479,
99th percentile 475-850, 750-1,500 distinct codes, zlib ratio 1.83-2.23. The
pedestal drifts slowly over the mission, by about 70 DN from 2012 to 2026.
Photon density varies with the sample and the campaign.

## Novelty and Strict v2

There is no other CheMin family at 16 bits, and no raw X-ray CCD frame from a
planetary surface instrument. EDA (8-bit) and EEA (32-bit) come from the same
volume but from different APIDs and files, and they hold FPGA-reduced
quantities (energy-windowed photon counts and energy histograms). This recipe
holds the raw detector DN. A preliminary Strict v2 gate on 27 probe frames
returned **OK**, with the nearest family
`usgs_grandbay_klein3900_sidescan_xtf_u16` at fdist 0.276. The gate on the
full build also returned OK (see Realized scope). No clone was found among the XFEL raw-detector families
(AGIPD, CSPAD, pnCCD), the SANS detector counts, or the 16-bit raw CCD
families (HARPS flats, SECCHI COR2).

## Source and rights

- Data set `MSL-M-CHEMIN-2-EDR-V1.0`, volume
  https://pds-geosciences.wustl.edu/msl/msl-m-chemin-2-edr-v1/mslcmn_0xxx/
- Citation: Vaniman, D., Mars Science Laboratory Chemistry & Mineralogy EDR
  Data V1.0, MSL-M-CHEMIN-2-EDR-V1.0, NASA Planetary Data System, 2012.
- License: CC0-1.0. https://science.data.nasa.gov/about/license says:
  "Unless the data file is marked with a restrictive notice or license, data
  that is provided from a NASA-led mission including observations,
  engineering, calibration, and auxiliary data are licensed as Creative
  Commons Zero. There are no restrictions on the usage of these data." No
  restrictive notice is present.
- Pins: `index.tab` MD5 `d816fba2dd03a1bda0e483710b723cef`. Volume MD5
  manifest `mslcmn_0xxx_261207.md5` (its name changes with each release).
  `sources.tsv` sha256
  `f842a77a3b40bcd32721c4e0b3af9f2804029d7c4ea76470ec1ca34991183964`.

## Scripts

- `download.sh`: one curl byte-range GET per frame (698,716 bytes) and one
  GET per label, 6 in parallel, `--retry 10`, stall-based speed limit, no
  `--max-time`. Each file is accepted only when its size and hash match the
  pins (label MD5; frame header SHA-256), otherwise it is re-fetched. It then
  runs `scripts/etr.py check`, which validates each label (MD5 and keywords)
  and each frame (pinned header SHA-256, checksum word, header words,
  housekeeping key, eligibility, 12-bit range).
- `build.sh`: `scripts/etr.py build` writes
  `samples/<id>/chemin_etr_raw_ccd_dn_u16/NNNN_solSSSSS_<product>_rRR.u16`,
  `index/<id>/samples.jsonl` and `filtered/<id>/build_summary.json`.
- `verify.sh`: `scripts/verify_etr.py`, which does not import `etr.py`. It
  has its own label scanner and housekeeping offsets, decodes with `struct`,
  byte-compares every sample, re-applies the policy, and checks the drop set,
  index fields and manifest totals.

## Realized scope

Built 2026-12-22: 688 frames emitted, 0 dropped by the pixel policy,
480,499,200 bytes, 344 sols (sol 27-4926), 377 products. Spread across frames
(min / p25 / median / p75 / max): median DN 437 / 443 / 470 / 511 / 537; 99th
percentile 476 / 499 / 668 / 825 / 978; max 3,673 / 3,709 / 3,769 / 4,008 /
4,095; distinct codes 671 / 1,035 / 1,352 / 1,487 / 1,703; pixels above
median + 300 403 / 964 / 2,933 / 3,682 / 4,707. `verify.sh` re-derived all
688 samples byte-for-byte. `tools/autocollect/gate.py` passed. Strict v2 on
the full build returned OK: nearest fdist 0.196
(`azure_llm2024_inference_generated_tokens_u16`, d_bf 0.195), then the Klein
sidescan at 0.206. The XFEL, JWST and raw-CCD 16-bit families are not among
the 10 nearest (all have fdist > 0.31). Best depth-3 ratio 2.47
(`zl.range_pack`), production gap -0.12%.
