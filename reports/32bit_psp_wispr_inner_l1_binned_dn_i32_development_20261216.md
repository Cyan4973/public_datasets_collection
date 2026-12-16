# Parker Solar Probe WISPR-Inner Level-1 int32 frames: development

## Outcome

`psp_wispr_inner_l1_binned_dn_i32` was accepted. It is the first Parker Solar Probe and first WISPR material in the corpus, local or downstream. Each sample is one whole Level-1 image from the WISPR inner telescope:
- 960 x 1024 detector data numbers (DN)
- the onboard sum of 5 exposures, 2x2 binned
- LOW camera gain, losslessly compressed onboard
- written unchanged as little-endian int32

Strict v2 measured the family STRONG. The nearest family is `tr_ood:nc_geiger_anson_2016_x_i32` at fdist 0.4251, with d_bf 0.325, best_bf 3.354, top op `zl.delta_int` and gap -0.02%.

## Source and rights

- Source: NASA GSFC HelioCloud public bucket `gov-nasa-hdrl-data1`, prefix `sdac/psp_wispr/fits/L1/YYYYMMDD/`. Access is anonymous HTTPS; the bucket is not requester-pays.
- Pinned objects: 162 V1 FITS files of 3,954,240 bytes each, 640,586,880 bytes in total. Each is pinned by key, size and MD5 (the single-part ETag), plus header facts (DATE-OBS, XPOSURE, DATAMIN, DATAMAX, DATAP99). Per-file SHA-256s are recorded at download time.
- The `sources.tsv` inventory has SHA-256 `4f02b019f828253425d2903df165e87b9419d3fb61a715f53dcf3dad331a56c8`.
- License: CC0-1.0, under the NASA Science Data license. That page says that, unless a data file is marked with a restrictive notice, data from NASA-led missions "are licensed as Creative Commons Zero. There are no restrictions on the usage of these data."
  - Parker Solar Probe is a NASA Living With a Star mission, and WISPR was built by NRL for NASA.
  - The full FITS header carries no license or restriction card.
  - The accepted `icon_ivm_a_l27_ion_drift_velocity_f64` recipe from the same bucket uses the same basis.

## Shape and conversion

- Natural record: one FITS primary HDU with BITPIX 32, NAXIS1 960, NAXIS2 1024, BSCALE 1 and BZERO 0.
- Header: seven 2880-byte blocks, so the data starts at byte 20,160.
- Conversion: 983,040 big-endian int32 values are byteswapped to little-endian and written row-major, with x fastest. There is one sample per file and no scaling, masking, cropping or tiling.
- Regime, checked on header keywords for every file (the file-name suffix is not used because it does not identify the detector):
  - DETECTOR 1, NBIN1 = NBIN2 = 2, NSUMEXP 5, NSUMBAD 0
  - GAINMODE LOW, GAINCMD 8, OFFSET 2238
  - IPBITSPP 19, COMPRESS Lossless, LEVEL L1, VERSION 1, DATAZER 0
- Exclusions: encounters 4-5 and a few calibration studies in encounters 12-13 used HIGH gain (GAINCMD 12), which gives a different DN scale, so they are excluded. WISPR-Outer frames, 1920x2048 full-resolution frames, V2 reprocessings and frames with a bad summed exposure are also excluded.
- Selection: 18 frames per encounter for encounters 6-14, evenly spaced over the header-passing frames within ±36 h of perihelion. The realized range is -35.2 to +34.9 h, at 0.062-0.118 AU from the Sun.
- Exposure time (XPOSURE, 16.6-44.8 s summed) varies by observing study and is recorded in each index row. It is the only scale variation in the family.

## Accepted output

| | |
|---|---|
| Pinned and kept frames | 162 / 162 (0 dropped by the degeneracy checks) |
| Per encounter | E06-E14: 18 each |
| Primary values | 159,252,480 |
| Primary bytes | 637,009,920 |
| Sample size | 983,040 values / 3,932,160 bytes (fixed) |
| Value range | 1,015 to 318,380 DN (DSATVAL 524,287) |
| Share of pixels above 65535 | 9.535% overall; per frame min 0.83%, median 7.97%, max 31.8% |
| Share of pixels above 32767 | per frame min 14.3%, median 32.2%, max 72.2% |
| Distinct values per frame | 67,399 to 147,462 |
| Index | `.data/index/psp_wispr_inner_l1_binned_dn_i32/samples.jsonl`, 162 rows |

## Judge checks

- **Gate:** `gate.py` passed with no warnings.
- **verify.sh:** I re-ran it myself and it exited 0 with VERIFY OK for 162 samples and 637,009,920 bytes.
- **No network in the build path:** `build.sh`, `build.py`, `selftest.py`, `verify.py` and `check_payload.py` contain no network calls. `discover.sh` is authoring-only.
- **Bytes:** I wrote my own struct decode of the FITS data and compared it with 7 samples spread across encounters E06-E14. All 7 are byte-identical.
  - Quantiles look like a real white-light sky: dark pedestal p1 of about 2k, medians 16k-35k, p99 65k-158k.
  - Maxima reach about 318k. That sits just under the sum-saturation ceiling of 5 x 4 x 16383, which fits bright objects and CAMSATPX 0-18.
  - The low bits are uniform, so there is no widened lattice.
  - BLANK=61166 appears at chance frequency, so there is no fill.
  - The 5-pixel border outside DSTOP1/DSTOP2 holds a native noisy dark pedestal, not a constant.
  - A downsampled render shows the F-corona gradient, vignetting, stars and particle streaks.
- **Near-duplicates:** the closest pair of frames (E10, 3.5 h apart, at perihelion) shares 0.13% identical pixels with a 1.4% mean relative difference. Other pairs differ by 8-17%. All 162 sample SHA-256s are unique.
- **Homogeneity:** I tallied the onboard-processing keywords the regime filter does not pin across all 162 headers. All are constant: COSMICR, IPCRSMUL, IPTRUNC 0, IPBIAS, IPMASK 0, IP_FUNC, IPCMPCTL, RECTROTA, the DSTART/DSTOP window, VERS_CAL and LEDSTATE. Only the ground `wispr_reduce.pro` version (v1.69/1.70/1.72) and XPOSURE vary. Every frame is a SYNOPTIC InnerFFV frame.
- **Rights:** I read the license evidence file that download.sh saved and dumped a full FITS header (no restrictive card). No credentials appear in any script.
- **Novelty:** `novelty.py --terms wispr psp_L1 parker heliospheric` found no match outside this candidate. The `--url` mode crashed on another recipe's malformed URL (a tool bug), so I grepped the manifests by hand: none references `psp_wispr`. `--type/--instrument/--archive` found 0 families with the same instrument line or archive collection.
- **Width:** int32 is the native BITPIX and the smallest standard width that holds 19-bit summed DN. Every frame exceeds 65535; the lowest per-frame maximum is 76,689.
- **Non-blocking notes:**
  - download.sh logs a false "licensed as Creative Commons Zero not found" WARNING. The page wraps "Creative Commons Zero" in an `<a>` link, so the grep misses it. The check only warns and the evidence file is stored intact.
  - The ten frames with less than 2% of pixels above 65535 sit at the far ends of the ±36 h windows. They are natural frames and still exceed 16 bits.
