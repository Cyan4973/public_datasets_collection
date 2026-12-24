# Juno SRU dark-sky radiation frame int16 development

## Outcome

Accepted `pds_rings_juno_sru_dark_sky_radiation_frame_dn_i16`. The recipe collects complete raw frames from the Juno Stellar Reference Unit (SRU-1), a star-tracker CCD, pointed at dark sky for radiation monitoring through Jupiter's belts. Each frame is a flat readout bias with penetrating energetic-particle hits and tracks.

This is a new source and instrument within an existing modality, raw 16-bit CCD and pixel-detector frames (compare `nasa_pds_msl_chemin_etr_raw_ccd_frame_u16`, `cxidb_13_lcls_amo_pnccd_spi_frames_i16` and `cxidb_217_lcls_cxi_cspad_raw_waxs_frames_i16`). The earlier Juno ASC u8 star-tracker attempt was a different instrument and width, and it was rejected as a `nicer_rawx_u8` clone. This family measures Strict v2 OK at 16 bits.

The recipe used both repair cycles:
1. The first fixed manifest and README figures that contradicted the realized index (max, bias range, hit fractions, attribution of the zero rows).
2. The second excluded 2 non-radiation frames, an orbit-45 stray-light band and an orbit-40 bright-source bleed column, and added a saturated-region guard to verify.

Both fixes are present and verified.

## Source and rights

- **Source:** NASA PDS Ring-Moon Systems Node, volume `JNOSRU_0001` (`JNO-J-SRU-EDR-2-L0-V1.0`), orbits 36-74, 2021-09 to 2025-07.
  - `INDEX/INDEX.TAB` is pinned by MD5 `61232c5a004262b0646082c7450ffadc` (from INDEX.LBL).
  - Each label is pinned by its INDEX.TAB MD5, and each `.FIT` by the label's `MD5_CHECKSUM`. All are recorded in `frames.tsv`.
- **License:** NASA Science Data license, CC0. From https://science.data.nasa.gov/about/license: "Unless the data file is marked with a restrictive notice or license, data that is provided from a NASA-led mission including observations, engineering, calibration, and auxiliary data are licensed as Creative Commons Zero. There are no restrictions on the usage of these data."
  - None of the 664 labels carries a copyright or restrictive notice.
  - Same basis as the accepted Juno JunoCam, MWR and UVS recipes.
- **Access:** anonymous HTTPS. No credentials, no personal data.

## Shape and conversion

**Natural record:** one SRU EDR frame, a 512x512 FITS primary HDU with BITPIX 16, big-endian, and no BZERO/BSCALE. The label gives `^IMAGE = 2881 <BYTES>`, `OFFSET 0` and `SCALING_FACTOR 1.0`.

**Conversion:** the 262,144 pixels are written unchanged as little-endian int16, line-major, one frame per sample. There is no crop, flip or scaling.
- The fixed 2,044-px zero readout border is kept.
- The archived zero-filled rows of 75 downlink-truncated or gapped frames are kept as stored, in 6-row packet units:
  - 68 frames are missing rows 0-5 and are truncated at the tail.
  - 2 are missing only rows 0-5.
  - 5 have a mid-frame gap (ERRATA-listed).
- Build withholds frames that are more than 50% zero; none reached that limit.

**Selection:**

| step | frames |
|---|---|
| INDEX.TAB rows | 1,199 |
| SRU EDR images | 1,160 |
| Label scope: TARGET_NAME `DARK SKY`, RATIONALE_DESC `Radiation`, `JNO:TDI_ON` `NO` | 689 |
| Minus 23 ERRATA corrupt or stray-light frames | 666 |
| Minus 2 inspection exclusions (saturated stray-light band; bleed column) | **664** |

**Exposure mix:**

| exposure | frames | median bias (DN) |
|---|---|---|
| 0.01 s | 353 | 554 |
| 0.05-0.3 s | 88 | 552 |
| 0.35-1.5 s | 93 | 558 |
| 2-5 s | 130 | 593 |

Unit, scale, CCD and readout mode are the same throughout.

## Accepted output

- Primary samples: 664, each 262,144 values (524,288 bytes)
- Primary values: 174,063,616
- Primary bytes: 348,127,232
- Download: about 353 MB in 1,329 files (354,881,337 bytes on disk, including the 2 inspection-excluded frames left from an earlier download)
- Per-frame median: 499-736 DN
- Realized max: 13,908 DN (SRU_1_2022272T140032_45_V01)
- Hit fraction above median+50: 0-39.4%
- Zeros: 4.0953% of values; 33 frames are more than 40% zero (max 48.6%)
- Largest region of 8-connected pixels >= 10,000 DN in any kept frame: 74 px

**Strict v2 (driver, 664 frames): OK.**
- best_bf 3.3732 (`zl.sparse_num`), gap -5.06%.
- Nearest family: local `ncnr_ng7sans_ornl_detector_counts_i16` at fdist 0.1434, d_bf 10.65%, c_top3 13.11%.
- No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `gate.py` PASS, no warnings.
- **verify.sh:** I ran it myself; exit 0. All 664 samples are byte-compared against verify_sru.py's independent struct decode, with 0 withheld.
- **Independent decode:** I decoded every 20th FIT myself (34 frames) with stdlib struct. Each header has SIMPLE, BITPIX 16 and no BZERO/BSCALE, and the data at byte 2880 equals the sample bytes exactly. The ~555 DN median rules out swapped bytes.
- **Manifest figures:** I recomputed every figure from the index and the bytes, and all match: max, bias range, per-exposure bias, hit fractions, the 75/68/2/5 zero-row structure (every run a multiple of 6 rows), 33 frames over 40% zero, 4.0953% zeros, and 664 unique SHA-256s.
- **Row- and column-median scan of all 664 frames:**
  - No sub-saturation stray-light glow.
  - About 60 long-exposure frames carry smooth, ~3-px-wide vertical star trails 100-765 DN above bias. These are natural dark-sky content from the spinning spacecraft, not artifacts. The manifest's "bias plus particle hits" wording does not mention them.
  - The orbit-45 frames next to the ERRATA stray-light window sit inside the envelope of other high-radiation frames.
- **Rights:** I fetched the NASA license page myself and quote it verbatim above. Grepping the labels found no restrictive text, and grepping the scripts found no credentials.
- **Novelty:** `novelty.py --url` crashes on a malformed URL in another recipe (a tooling bug), so I grepped the manifests directly. The source host appears only in unrelated Cassini ISS and CORSS volumes. The term, type, instrument and archive searches return no SRU or star-tracker radiation-frame family locally or downstream.
- **Residual note:** the README's breadth section still shows the pre-repair 666-frame numbers (labelled as such). The driver's 664-frame measurement above is authoritative.
