# MSL CheMin ETR raw X-ray CCD frames uint16 development

## Outcome

Accepted `nasa_pds_msl_chemin_etr_raw_ccd_frame_u16`: raw readouts of the Curiosity rover's CheMin X-ray CCD, taken from the PDS data set `MSL-M-CHEMIN-2-EDR-V1.0` (volume `mslcmn_0xxx`), product type `CHEMIN_ETR` (APID 162, `ChmnTransmitRaw`).

This family is distinct from the two accepted CheMin recipes from the same volume. `nasa_pds_msl_chemin_eda_xrd_photon_count_maps_u8` (APID 151) holds the FPGA's energy-windowed Co-Kα photon-count maps. `nasa_pds_msl_chemin_eea_energy_histogram_counts_u32` (APID 153) holds 4,096-channel energy histograms. This recipe holds the detector input those products are derived from: unprocessed 12-bit ADC digital numbers (a cooled-CCD bias pedestal, read noise, sparse single-photon diffraction and fluorescence events, hot pixels and cosmic rays). The source products and files differ from those of the other two recipes, and so does the quantity.

## Source and rights

- Source: PDS Geosciences Node, `https://pds-geosciences.wustl.edu/msl/msl-m-chemin-2-edr-v1/mslcmn_0xxx/data/solNNNNN/cm[ab]_*etr*.dat` plus detached `.lbl`
- Discovery pins: `index/index.tab` (17,937,660 bytes, MD5 `d816fba2dd03a1bda0e483710b723cef`, 26,535 rows, 2,741 `CHEMIN_ETR`) and the volume manifest `mslcmn_0xxx_261207.md5` (sha256 `16a7b102…`)
- Plan: `sources.tsv` (sha256 `f842a77a3b40bcd32721c4e0b3af9f2804029d7c4ea76470ec1ca34991183964`). It pins 688 frame rows by URL, row offset, the SHA-256 of the 312-byte header and housekeeping block, and the trailing checksum word. It pins 377 labels by size and volume-manifest MD5.
- Pinned download: 483,364,368 bytes (688 × 698,716-byte rows fetched by HTTP byte range, plus 2,647,760 label bytes)
- License: CC0-1.0. `https://science.data.nasa.gov/about/license` states that data from NASA-led missions, including observations, engineering, calibration and auxiliary data, are licensed as Creative Commons Zero unless the data file is marked with a restrictive notice. MSL is NASA-led, and none of the 2,741 ETR labels carry any license, copyright or restriction text.

## Shape and conversion

Each natural record is one row of an ETR `TRANSMIT_RAW_TABLE`, i.e. one CCD frame. Rows are 698,716 bytes, laid out per `CHMN_EDR_TRANSMIT_RAW.FMT`:

- 12-byte frame header (698712 / 0x4FA00001 / 698700)
- 300-byte housekeeping block (`CHMN_EDR_HOUSEKEEPING.FMT`)
- `SCIENCE_DATA`, 349,200 × MSB uint16 at START_BYTE 313
- 4-byte Fletcher checksum

The sample is `SCIENCE_DATA` byte-swapped to little-endian, shape [582 ccd_line, 600 ccd_sample], row-major. There is no scaling, bias subtraction, cropping or tiling. The header, housekeeping and checksum are never emitted. Any value above 4095 is fatal.

The population is 14,141 frames in 2,741 products (9.88 GB, above the 1 GB cap). Eligibility rules:

- header words must be nominal;
- PARAMETERS[26,28,36,37] must equal 582 / 10 s / 0 / 4095 (9 frames fail, 8 of them with 0xFF00-filled housekeeping);
- INSTRUMENT_STATUS must have the ANALYSIS_MODE, XRAY_SOURCE_ENABLE_ASSERT, XRAY_SOURCE_POWER_MODE and CRYO_COOLER_COOLING_MODE bits set (577 frames fail, mostly 0x8161: frame 0 or post-analysis frames with the X-ray source not enabled);
- a frame whose housekeeping (TIME, RAW_FRAME_NUMBER) key was already seen is a re-downlink and is excluded (99 frames).

That leaves 13,456 eligible frames on 344 sols. Two frames per sol are taken at evenly spaced positions in (SCLK, row) order. The build pixel policy (median > 1000 DN, < 100 distinct values, > 1% saturated, or a duplicate payload) dropped nothing.

## Accepted output

- Primary samples: 688 (one per CCD frame), from 377 products over 344 sols (sol 27-4926, 2012-2026)
- Values per sample: 349,200 (582 × 600); bytes per sample: 698,400
- Primary values: 240,249,600
- Primary bytes: 480,499,200
- Dropped by the pixel policy: 0
- Per-frame spread (min / p5 / median / p95 / max):
  - median DN: 437 / 443 / 470 / 511 / 537
  - p99: 476 / 499 / 668 / 825 / 978
  - max: 3,673 / 3,709 / 3,769 / 4,008 / 4,095
  - distinct codes: 671 / 1,035 / 1,352 / 1,487 / 1,703
  - pixels above median+300: 403 / 964 / 2,933 / 3,682 / 4,707
  - The README's "Realized scope" labels these p25/p75; they are p5/p95 per the build code.
- Strict v2: OK. Nearest family is `azure_llm2024_inference_generated_tokens_u16` (fdist 0.196, d_bf 0.195). Best depth-3 ratio 2.47 (`zl.range_pack`), production gap -0.12%, mode share 3.2%. No redundant series, sibling-clone, fill or interleave warnings.

The local build and the independent byte-for-byte verification both completed against the pinned byte ranges.

## Judge checks

- `gate.py`: PASS, with no warnings.
- `verify.sh`, run by me: verified 688 samples, 0 dropped, 344 sols, 480,499,200 bytes, 377 labels. The verifier does not import `etr.py`: it uses its own label regexes and housekeeping offsets, decodes with `struct`, and byte-compares every sample. build.sh and verify.sh read only local `.data/` files.
- Field offsets: I read the PDS format files `CHMN_EDR_TRANSMIT_RAW.FMT` and `CHMN_EDR_HOUSEKEEPING.FMT` and checked the code's offsets against them:
  - SCIENCE_DATA starts at byte 313;
  - TIME, INSTRUMENT_STATUS and RAW_FRAME_NUMBER are at housekeeping bytes 193, 197 and 219;
  - PARAMETERS[26] = rows of CCD data (582);
  - control-word bits 24-27 map to 0x0100, 0x0080, 0x0040 and 0x0020.
- Bytes: I decoded 10 frames across the mission independently from the raw rows, and they match the samples exactly.
  - Values sit on a 12-bit lattice (max ≤ 4095) and the low 2 bits are flat, so no codes were widened.
  - Halves, column parity and row parity share one pedestal, so there is no interleave.
  - Same-sol pairs are distinct exposures (~2% of pixels equal).
  - All 688 hashes are unique, and no pair of frames shares more than 4.5% of 4,000 fixed probe pixels.
- Status rule: I tallied the status words in all 14,141 discovery headers. In the builder's probe rows, the excluded 0x8161 frames carry about 450-760 bright pixels, against 1,500-3,900 for routine kept frames. This is positive evidence for the "mimics" bit reading. Even if the reading were wrong, the frames affected are the same raw-DN quantity, so homogeneity is not at risk.
- Rights: I fetched the license page myself. I also scanned all 2,741 ETR labels for restrictive notices and found none. The scripts contain no credentials.
- Novelty: `novelty.py --url` crashes in the tool (urlparse on a corpus URL). A manifest grep for `msl-m-chemin`/`mslcmn` finds only the EDA u8 and EEA u32 recipes, which use different APIDs and files. The descriptive breadth keys have no matches, but the vocabulary already holds 16-bit `raw_space_frame` members and XFEL raw X-ray detector frames, so the novelty is labeled `new_content_same_modality`.
