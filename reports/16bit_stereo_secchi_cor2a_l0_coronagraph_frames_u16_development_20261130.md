# STEREO-A SECCHI COR2 Level-0 coronagraph frames uint16 development

## Outcome

Accepted `stereo_secchi_cor2a_l0_coronagraph_frames_u16`. It holds 45 whole 2048 x 2048 total-brightness images from the COR2 externally occulted white-light coronagraph on STEREO-Ahead, taken from the NASA STEREO Science Center Level-0 FITS archive. It is the first coronagraph material in the corpus. Among 16-bit space-CCD frame families (`raw_space_frame`), the closest are TRACE 171 EUV, IRIS FUV, Mastcam-Z and Cassini VIMS. This family adds a dark occulter disk, a steep radial K+F-corona gradient, field-stop vignetting, stars and cosmic rays, a bias floor near 2060 DN and an onboard clip near 12560 DN. Novelty kind is `new_content_same_modality`. zlsim verdict is OK (nearest family `downstream:srtm_skadi_elevation` at 0.0972).

## Source and rights

- Source: https://stereo-ssc.nascom.nasa.gov/data/ins_data/secchi/L0/a/img/cor2/<YYYYMMDD>/<YYYYMMDD_HHMMSS>_d4c2A.fts
- 45 frames are pinned in `sources.tsv`: URL, size, Last-Modified, DATE-OBS, header length and header SHA-256. Full-file SHA-256 values are recorded in `download_plan.tsv` at download time.
- Downloaded bytes: 379,134,720 (FITS), plus the 72 KB license page.
- License: CC0-1.0. The NASA science data license page reads: "Unless the data file is marked with a restrictive notice or license, data that is provided from a NASA-led mission including observations, engineering, calibration, and auxiliary data are licensed as Creative Commons Zero." STEREO is a NASA Solar Terrestrial Probes mission, and the FITS headers carry no restrictive notice. data.gov lists STEREO-A SECCHI FITS data as US government works with access level public. `download.sh` re-checks the CC0 sentence.

## Shape and conversion

Each natural record is one COR2-A L0 `d4c2A.fts` file, holding one image. The recipe:

1. parses the primary header to END (20,160 bytes before 2017, 23,040 bytes after);
2. reads 2048 x 2048 big-endian int16;
3. adds BZERO 32768;
4. writes little-endian uint16 in FITS order.

Nothing is cropped, calibrated or masked. The trailing ASCII TABLE extension is validated but not emitted.

Build and verify enforce one regime:

- STEREO_A COR2, SEB_PROG DOUBLE, POLAR 1001, N_IMAGES 3, SUMMED = IPSUM = CCDSUM = 1
- COMPRSSN 93 (ICER3), onboard IP program 41 61 62 71 72 76 130 93
- NMISSING 0, DATAZER 0, DIV2CORR T, GAINMODE HIGH, OFFSET 600, BIASMEAN 2000-2100

Every value is even, an effect of ICER's divide-by-2 and the ground pipeline's doubling. Zero pixels, odd values, values outside 1900..16383 and degenerate frames are fatal.

Target days are the 15th of January, May and September, 2008-2026. 45 of the 57 target days are realized. The 12 skipped days are documented:

- 5 ICER6-only days
- 4 days in the conjunction gap
- 2 missing day directories
- 1 day whose first frames have DATAZER > 0

## Accepted output

- Primary samples: 45 (one series, `cor2a_total_brightness_dn_u16`)
- Primary values: 188,743,680
- Primary bytes: 377,487,360
- Sample size: 4,194,304 values (8,388,608 bytes) each
- Years covered: 17:
  - 3 frames per year in 2008-2012, 2017-2020 and 2022-2024
  - 2 frames in 2016, 2021, 2025 and 2026
  - 1 frame in 2014
- Global value range: 2042..12566. 4,942-5,096 distinct values per frame.
- Most common value (bias floor, 2058-2066): at most 9.99% of a frame.
- Frames carrying the `idecomp` Status1 note (2021 onward): 15, each flagged in the index
- Aggregate decoded SHA-256: `8f2d48ddc3a2ee7b4869f1bf5576d8d0ec832084c6ea12e2ee5f20f5f413cee6`

## Judge checks

- **Gate.** `gate.py` passed with no warnings: values=188,743,680, bytes=377,487,360, samples=45, median=4,194,304, widths=[16].
- **verify.sh.** My own run passed: `verify ok: samples=45 bytes=377487360 years=17`. Build and verify read only local files. I found no network calls and no credentials in the scripts.
- **Independent decode.** My own `struct` decode (`>h` + 32768) of 5 FITS files (2008, 2011, 2017, 2021, 2026) matches the samples byte for byte.
- **Radial profile about CRPIX.** It shows a real coronagraph:
  - occulter at bias (mean about 2110)
  - bright inner ring at r 128-256 (mean about 4000), reaching the 12554-12562 clip
  - monotone falloff to about 2240 DN at r 1024
  - bias beyond the field stop
- **Status1 frames.** A block scan of all 45 frames (548 blocks of 64x64 in the r 300-900 annulus per frame) found no flat or bias-level blocks. The 2021+ Status1-note frames show no segment corruption, and their floor, ceiling and distinct-value counts match 2008-2020.
- **Near-duplicates.** Consecutive frames correlate at about 0.996 in large-scale block means (static F-corona and vignetting). Pixel by pixel they differ by a median of 30-48 DN (p90 84-110), against a 4 DN median adjacent-pixel step, so they are not near-duplicates.
- **Rights.** I read the local copy of the license page myself (CC0 sentence present). The header cards contain no license or restriction notice, and data.gov lists SECCHI FITS data as public US government works.
- **Novelty.**
  - `novelty.py --url`: the only match on the same host is the IMPACT magnetometer f32 recipe.
  - Terms secchi, coronagraph, cor2, lasco, soho and occulter: no matches in datasets, the registry, the ledger or downstream.
  - `--type raw_space_frame`: 11 families. Same instrument_line: 0. Same archive_collection: 0.
  - I label this `new_content_same_modality`, not `new_modality`, because 16-bit space-CCD frames already exist.
- **Caveats.** Values are Level-0 DN reconstructed from onboard ICER3 lossy compression (COMPFACT about 14) on an even-only lattice. That is the native archived product. The bias floor drifts from 2058 to 2066 DN over the mission, which is detector aging within one unit and lattice.
