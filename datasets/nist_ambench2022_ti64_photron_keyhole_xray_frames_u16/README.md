# NIST AM Bench 2022 (mds2-2525): high-speed synchrotron X-ray frames of laser melting in Ti-6Al-4V (uint16, 12-bit MSB-aligned)

Status: staging. Built and verified: 279 frames, 221,440,000 bytes, one primary
series `xray_frame_dn_u16`. `gate.py` passes.

## Source

- NIST Public Data Repository record **mds2-2525**, *Asynchronous AM Bench
  2022 Challenge Data: Real-time, simultaneous absorptance and high-speed
  X-ray imaging*, doi:10.18434/mds2-2525 (RMM version 1.3.2, README v2.0.0).
  Authors: Simonds, Tanner, Artusio-Glimpse, Williams, Parab, Zhao, Sun.
- License: the RMM record declares `"license": "https://www.nist.gov/open/license"`
  and `"accessLevel": "public"`. That page states: "Pursuant to title 17
  United States Code Section 105, works of NIST employees are not subject to
  copyright protection in the United States. This data/work may be subject to
  foreign copyright." `download.sh` re-checks the license URL, access level
  and pinned component sizes, sha256 values and download URLs on every run.
- Setup, from `2525_README_v200.txt` (fetched with its sha256 pinned):
  - All data were taken at the **32-ID-B beamline of the Advanced Photon
    Source** (Argonne), 12-13 June 2019.
  - High-speed X-ray imaging "similar to" Parab et al. 2018 (J. Synchrotron
    Rad. 25, 1467), at **50,000 frames per second with a 2.5 µs exposure**.
  - The laser was a 1070 nm Yb fiber laser with a 122.5 µm spot, incident
    at 7°, inside an integrating sphere that measured absorptance at the
    same time.
  - Samples are **Ti-6Al-4V** from NIST SRM 654b, thinned to about 300 µm
    along the X-ray direction, in argon.
  - Two configurations: a stationary laser spot ("Spot", ~2 ms pulse) and a
    700 mm/s scan ("Scan").
  - The README does not name the scintillator or optics. Parab et al. 2018
    describe a scintillator imaged onto the high-speed camera, but that
    detail is not restated for this record.
- Camera, from the Scan zip's Photron `.cih` header:
  - FASTCAM SA-Z type 2100K-M-64GB, record rate 50000 fps, shutter 1/400000 s
    (Shutter Type2 2500 ns), 1024x400, 451 of 111,835 recorded frames saved.
  - Color Bit 16, **EffectiveBit Depth 12, EffectiveBit Side Higher**,
    shading on, Pre-LUT DEF1, gain 1.0, gamma 1.00, recorded 2019-06-13.
  - The Spot zip ships no `.cih`. Its 640x600 ROI and the shared DN scale
    come from the frames themselves.

## What is collected

Only the two raw image zips are used:

| run | resource | bytes | sha256 | frames | ROI (W x H) | frame bytes |
|---|---|---|---|---|---|---|
| scan | `Scan on Bare Metal_XrayImages_Raw.zip` | 210,482,529 | `73487022…` | 451 | 1024 x 400 | 819,200 |
| spot | `Spot on Bare Metal_XrayImages_Raw.zip` | 178,878,695 | `9b2bf101…` | 451 | 640 x 600 | 768,000 |

The processed, captioned and wAbsorption zips, the AVIs, the CSVs and the
aluminium challenge tables are not downloaded. They are derived products or
other quantities. The download URLs are the exact percent-encoded
`downloadURL` values from the RMM record; unencoded URLs return HTML.

One sample is **one camera frame**, written unchanged as row-major
little-endian uint16, with the geometry recorded per sample (`sample_shape`,
`roi_geometry`).

### Frame selection (justification)

1. **Only full-field beam-on frames are kept.** Each run ends with the X-ray
   shutter closing. Measured on all 902 decoded frames:
   - the shutter blanks the **top and bottom bands of the field first**,
     while the centre stays lit for a few more frames, so the frame median
     falls only gradually (Scan 8976/8512/7840 for frames 420-422; Spot
     9200/8848/8544/8256/7504 for frames 417-421) but the low tail collapses
     at once;
   - the lower 1st percentile p1 = `sorted(values)[(n-1)//100]` separates the
     regimes cleanly: steady beam-on frames have p1 6176-7216 (Scan
     6528-7216, Spot 6176-6640), every fading or dark frame has p1 <= 1520;
   - Scan p1 falls from 6688 (frame 419) to 1120 (frame 420); Spot p1 falls
     from 6400 (frame 416) to 1520 (frame 417);
   - after the fade come camera dark frames (median 16-48, 22-27 distinct
     values).

   A frame is therefore kept only if its **p1 is >= 4096** (code 256 of
   4096). The rule is applied identically and independently in `build.sh`
   (`scripts/ambench_lib.py`) and `verify.sh`. The kept frames must form a
   contiguous prefix starting at frame 1 (fatal otherwise). All excluded frames
   are listed with their median and p1 in `ingest_stats.json` (reason
   `beam_off_or_shutter_fade`). An earlier median >= 4096 rule admitted three
   partly blanked frames (Scan 421, Spot 418, Spot 421: p1 544/656/224, 15.3 %
   / 9.4 % / 47.1 % of pixels below 2048). The p1 rule excludes them.
2. **Uniform temporal stride of 3**: frame numbers 1, 4, 7, ... (60 µs
   apart). At 50 kfps adjacent frames are 20 µs apart and almost identical
   outside the melt-pool region, so all ~835 full-field frames (~660 MB)
   would mostly add near-duplicates. Downstream selection uses about 100 MB
   per family. A stride of 3 keeps every phase of each run (pre-laser solid
   plate, melt-pool onset, keyhole oscillation, solidification) at ~221 MB,
   well above that, and the rule is deterministic.

Realized:

| run | full-field frames | excluded (shutter fade + dark) | emitted | bytes |
|---|---|---|---|---|
| scan | 1..419 | 420-451 (32) | 140 | 114,688,000 |
| spot | 1..416 | 417-451 (35) | 139 | 106,752,000 |
| total | 835 | 67 | **279** | **221,440,000** |

Emitted values range over 1600..65520 (bitwise OR 0xFFF0). 101 frames contain
a few saturated pixels (65520), at most 0.012 % of a frame. The largest
single-value fraction in any emitted frame is 0.9 %.

## Encoding facts (probe; re-checked at build)

- Zip: classic (no zip64), deflate, flag 0, one directory per zip.
  - Scan: 453 members, namely 451 `031_Ti64_P40S700_S2F2.8mm_U18G12NNNNN.tif`
    + `.cih` + `Thumbs.db`.
  - Spot: 452 members, namely 451 `015_Ti64_P23t2077um_S2F2.8mm_U18G12NNNNN.tif`
    + `Thumbs.db`.
  - Any other member, a missing or duplicate frame number, or an unexpected
    uncompressed size (820,146 / 768,946 B) is fatal.
- TIFF (Photron FASTCAM Viewer 3.6.3):
  - `II*`, 11 tags: BitsPerSample 16, Compression 1, Photometric 1,
    SamplesPerPixel 1, PlanarConfig 1, Orientation 1.
  - RowsPerStrip 4 (scan) or 6 (spot), so **100 contiguous strips** starting
    at byte 8. The IFD follows the pixels, then the strip arrays.
- Values: **12 significant bits MSB-aligned** (value = code << 4, all
  multiples of 16). Every value of every one of the 902 frames, excluded
  ones included, must have `v & 0xF == 0` (fatal otherwise).
- Probe statistics: Scan frame 200 has min 2400, p1 6656, median 9344,
  p99 48608, max 65520 and 3662 distinct values. Spot frame 226 has p1 6192,
  median 9328, p99 43520, max 47440. The scan run reaches 65520 (saturation)
  on a few pixels (<= 0.01 % per probed frame). Saturated pixels are kept.
- **Not** right-shifted, dark-subtracted or flat-fielded.

## Homogeneity

Both runs share one camera, beamline, exposure, frame rate, material, sample
preparation and session (12-13 June 2019), and one DN scale: full-field beam-on
medians are 8,864-9,824 and p1 6,176-7,216 in both. They differ in camera ROI
geometry (1024x400 vs 640x600) and laser motion (scan vs spot). That is the
same material and process, viewed with two window sizes, so they are one
series.

## Scripts

- `download.sh`:
  1. Checks the RMM record: license, accessLevel, and each pinned
     component's size, sha256 and downloadURL.
  2. Fetches the README (sha256 pinned; must name APS 32-ID-B).
  3. Fetches both zips with resumable curl (`-C -`, stall-based abort, no
     `--max-time`) and verifies the sha256 values.
  4. Parses each central directory, checks the member list, and decodes the
     first frame.
- `build.sh`: walks the zip central directory, inflates each member
  (CRC-checked), validates the TIFF, checks the 12-bit alignment of every
  frame, classifies full-field beam-on frames (p1 >= 4096) and writes the
  stride-3 frames. It
  writes `index/<id>/samples.jsonl` (per-frame run, member, frame number,
  time offset, geometry, min/max/median/p1/mean, distinct values, mode fraction,
  saturated count, sha256) and `filtered/<id>/ingest_stats.json` (per-run
  `.cih` metadata, per-frame median and p1, excluded-frame list).
- `verify.sh`: independent re-derivation.
  - The zip is walked sequentially by local headers with a streaming
    inflater, not through the central directory.
  - The TIFF reader gathers each strip from its own offset/count.
  - The p1 beam-on rule, stride, alignment and degeneracy checks are
    recomputed from its own sorted values.
  - Sample bytes, sha256, index fields, the sample-directory listing, ingest
    stats and the manifest scope are compared.
- `scripts/selftest.py`: synthetic zip of Photron-layout TIFFs, which
  cross-checks both parse paths, the p1 rule (a partly blanked frame with
  a bright median must be excluded) and the error paths
  (`python3 -I scripts/selftest.py scripts /tmp/<scratch>`).

## Novelty and risks

- Novelty: **new content in a known modality (new source)**. 16-bit X-ray
  transmission images already exist locally (`tcia_cmmd_mammography_u16`,
  `tcia_covid19_ny_sbu_chest_cr_u16`, `tcia_ldct_siemens_ct_projections_u16`).
  What this recipe adds is high-speed synchrotron imaging of laser melt-pool
  and keyhole dynamics: raw 12-bit MSB-aligned camera DN behind a
  scintillator, not clinical detector output.
  - Other related accepted families:
    - `irrmc_aps19id_adsc_q315_diffraction_frames_u16` (APS diffraction
      frames);
    - `nist_ammt_overhang_x16_meltpool_camera_u8` (visible coaxial melt-pool
      camera);
    - `fairmast_rba_photron_fast_camera_u8` (visible tokamak Photron camera).
  - Measured zlsim verdict (reported by the acceptance judge): **OK**, nearest
    downstream family `silicon_ebsd_detector_u16` at 0.109.
- Scope is two experiments only. Frames within a run are strongly correlated
  (fixed background with a small, evolving melt region), which is the reason
  for the stride.
- Run names encode upstream parameters (`P40S700`, `P23t2077um`) that the
  README does not decode. They are kept verbatim as provenance and not
  interpreted.
