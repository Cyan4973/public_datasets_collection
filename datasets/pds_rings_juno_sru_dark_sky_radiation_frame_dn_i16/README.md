# Juno SRU dark-sky radiation-monitoring raw CCD frames (int16)

Raw 512x512 frames from the Juno **Stellar Reference Unit** (SRU-1, a
star-tracker CCD) pointed at dark sky for radiation monitoring through
Jupiter's radiation belts. Each frame is a flat readout bias (per-frame
median 499-736 DN) with penetrating energetic-particle hits and tracks
(realized maximum 13,908 DN; the brightest hits cluster at 13,250-13,908
DN). One frame is one sample of 262,144 values, written unchanged as
little-endian int16. 75 frames contain whole
zero-filled rows from downlink truncation or packet loss, and are kept as
stored (see Selection).

- Source: NASA PDS Ring-Moon Systems Node, volume `JNOSRU_0001`
  (`JNO-J-SRU-EDR-2-L0-V1.0`), orbits 36-74, 2021-09 to 2025-07.
  <https://pds-rings.seti.org/holdings/volumes/JNOSRU_xxxx/JNOSRU_0001/>
- License: NASA science data license, CC0 for NASA-led mission data
  including engineering data (<https://science.data.nasa.gov/about/license>).
  The volume carries no restrictive notice.
- Scope: 664 frames, 174,063,616 values, 348,127,232 bytes. The download is
  about 353 MB in 1,329 files.

## Selection (`discover.sh` → `frames.tsv`, `excluded.tsv`)

| step | count |
|---|---|
| INDEX.TAB rows | 1,199 |
| SRU_EDR image products (count-rate tables dropped) | 1,160 |
| label TARGET_NAME "DARK SKY", RATIONALE_DESC "Radiation", JNO:TDI_ON "NO" | 689 |
| minus 23 ERRATA.TXT corrupt/stray-light frames (`excluded.tsv`) | 666 |
| minus 2 inspection exclusions, not radiation-hit material (`excluded.tsv`) | **664** |

The scout card says every EDR is a dark-sky radiation frame. That is
**wrong**: 160 are "Stars" frames and 108 "Calibration" frames (both TDI on).
Others are Orion, rings, moons and the Jupiter dark side, mostly TDI on, plus
44 "Radiation Near Magnetic Equator" frames. All of these are excluded. The
screener's literal `RATIONALE_DESC = 'Radiation'` rule is applied, and
TDI-mode frames are excluded as a different readout mode.

ERRATA exclusions (23 in scope): orbit 45 stray light (4), orbit 47
mass-memory corruption (14 of its 17 listed frames; the other 3 are out of
scope anyway), the orbit 60 Callisto saturation (1), and corrupted pixel
values in orbit 73 (1) and orbit 74 (3). The remaining ERRATA-listed frames
(orbits 45 first-row, 53, 55, 66 and the rest of 73/74) are not dark-sky
'Radiation' TDI-off frames.

Inspection exclusions (2, `INSPECTION_EXCLUDE` in `scripts/discover.py`,
listed in `excluded.tsv` with an `inspection:` reason). ERRATA.TXT does not
list these frames, but byte inspection shows they are not radiation-hit
material, and the recipe already excludes the ERRATA frames with the same
signatures:

- `SRU_1_2022272T160032_45_V01`: stray-light saturation band. Rows ~448-509
  form one 8-connected region of 15,813 px >= 10,000 DN, at the ~15,100 DN
  plateau of the ERRATA orbit-45 stray-light frames 153032/165602 that
  bracket it in time.
- `SRU_1_2022055T120030_40_V01`: bright-source saturation bleed column,
  ~5 columns x full height, one region of 2,605 px >= 10,000 DN. This is
  analogous to the ERRATA Callisto-saturation exclusion.

`verify.sh` guards this signature: it fails any sample whose largest
8-connected region of pixels >= 10,000 DN exceeds 1,000 px. In the kept
frames the largest such region is 74 px (`SRU_1_2023136T080618_51_V01`).

Zero-filled rows. 75 of the 664 frames have more zeros than the fixed
2,044-pixel border, and all 75 have whole zero-filled rows in 6-row
downlink-packet units:

- 70 lack rows 0-5, and 68 of those are also truncated from a row between
  270 and 498 through row 509.
- Only 5 frames are listed in ERRATA.TXT: the mid-frame 6- or 12-row gaps of
  orbits 53, 55, 56, 62 and 74. The other 70 are unlisted downlink
  truncations.
- 33 frames are more than 40% zero (maximum 48.6%). Zeros make up 4.1%
  (4.0953%) of all stored values.

These frames are kept as stored, because they are the archived products.
They are subject to the existing rule that build withholds and logs any frame
with more than 50% zero pixels; none reached it. The zero rows are not
masked or flagged in the sample bytes, but they can be detected as all-zero
lines.

Exposure mix (s: frames): 0.01: 353, 0.05-0.3: 88, 0.35-1.5: 93, 2-5: 130.
The 0.01 s frames are the high-radiation ones: 0%-39.4% of pixels lie above
median+50 DN, and the per-orbit-band median runs from 1.3% (orbits 36-45) to
5.9% (orbits 66-74). Longer exposures (0.05-5 s) are taken in quieter
conditions (0.0004%-9.3%, median 0.56%). The per-frame median bias is
499-736 DN overall. It is about 40 DN higher at 2-5 s (median 593 DN) than at
0.05-0.3 s (552 DN), from dark current. Unit, scale, bias floor, CCD and readout
mode are the same throughout, so all exposures form one family. Exposure
and orbit are recorded per sample in the index.

## Conversion

`.FIT` = one 2,880-byte FITS header (BITPIX 16, NAXIS 512x512, no
BZERO/BSCALE) followed by 524,288 bytes of big-endian int16 pixels and FITS
padding. The label pointer `^IMAGE = 2881 <BYTES>` means byte offset 2880. The file
size is derived from the header, giving 529,920 bytes; the label's
`RECORD_BYTES 532800` is not used. Pixels are copied unchanged to
little-endian: no crop, flip or scaling. The fixed zero readout border
(columns 0-1 and lines 510-511, 2,044 pixels) is kept. So are the
zero-filled missing rows of the 75 truncated or gapped frames described under
Selection: nothing is masked, interpolated or cropped.

## Integrity

- INDEX.TAB pinned by MD5 (from INDEX.LBL). Label MD5s are taken from
  INDEX.TAB, and FIT MD5s from each label's `MD5_CHECKSUM`. All of them are
  stored in `frames.tsv` and checked on download, build and verify.
- `scripts/selftest_sru.py` is a synthetic FITS+label round trip through both
  decoders, with negative cases: BZERO, BSCALE, BITPIX, NAXIS, size, padding,
  MD5, and out-of-scope labels.
- `verify.sh` → `scripts/verify_sru.py` is an independent implementation: its
  own label and FITS card parsing, and `struct` decoding instead of
  `array.byteswap`. It byte-compares every sample, recomputes all index stats,
  re-applies the withholding policy, and rejects degenerate samples, stray
  files and manifest drift.

## Breadth pre-check (authoring, 2026-12-23)

`zlsim.py gate` (Strict v2) was run on 119 frames, stratified by exposure
class (4) and orbit band (36-45, 46-55, 56-65, 66-74) and proportional to
population: **OK**. The nearest family was
`ncnr_ng7sans_ornl_detector_counts_i16` (fdist 0.141, d_bf 8.3%, c_top3 10.7%),
with a production gap of -4.1%. A 41-frame systematic sample also gave OK
(nearest `pixel_raw_bayer_cfa_u16`, fdist 0.245). A 0.01 s-only subset was
closer to `rgb_camera_frames_u16` (d_bf 0.5%, c_top3 6%; only the gap
criterion kept it OK), so pinning a single exposure would make the family
*less* distinct. All exposures are therefore kept.

## Breadth check on the realized output (pre-repair 666-frame build, 2026-12-23)

Measured before the 2 inspection exclusions; the driver re-measures the
664-frame output. `strict_v2.py gate` on all 666 then-built samples:
**OK**, with no redundant
series and no sibling clones. Best OpenZL ratio is 3.489 (`zl.sparse_num`),
and the production gap is -4.1%. The nearest families:
`ncnr_ng7sans_ornl_detector_counts_i16` (local; fdist 0.153, d_bf 14.0%,
c_top3 16.4%), `tr_ood:ng7sans_ornl_detector_counts_i16` (fdist 0.164),
`gbm_cspec_n0_channel_counts_u16` (fdist 0.20) and
`tr_ood:rgb_camera_frames_u16` (fdist 0.219, d_bf 13.0%). None meets any of
the clone thresholds.

## Run

```bash
bash staging/pds_rings_juno_sru_dark_sky_radiation_frame_dn_i16/download.sh   # JOBS=6 parallel curl
bash staging/pds_rings_juno_sru_dark_sky_radiation_frame_dn_i16/build.sh
bash staging/pds_rings_juno_sru_dark_sky_radiation_frame_dn_i16/verify.sh
```

Logs are written to `$DATA_DIR/logs/pds_rings_juno_sru_dark_sky_radiation_frame_dn_i16/`.
