# CANOE Oculus M3000d imaging-sonar polar frames (uint8): development report

## Outcome

The recipe `canoe_oculus_m3000d_imaging_sonar_polar_u8` is accepted. Each sample is one native 8-bit polar frame from the forward-looking multibeam imaging sonar on the UTIAS CANOE survey canoe: 378 range bins x 512 beams. The data come from a lake and a reservoir in Ontario, August 2025.

This is the first forward-looking imaging-sonar family in the corpus, but not a new modality. Acoustic beam x range backscatter already exists at 8 bits (`noaa_wcsd_em302_water_column_i8`), and there are sidescan (u16) and multibeam seabed (i16) families. The novelty is a new source and instrument class:
- a 1.2 MHz, 130-degree horizontal fan;
- 143-code gain-ladder output;
- near-range ringing and a dense centre-beam pattern.

The card's `new_modality` label is downgraded to `new_source`.

## Source and rights

- **Source:** the official UTIAS ASRL bucket `s3://canoe-data` (us-west-2), registered on the AWS Open Data Registry and read anonymously over HTTPS.
- **Licence:** CC BY 4.0. pycanoe `DATA_LICENSE.md` (290 bytes, SHA-256 `8b05060e93a889bfa0ba6c4ef70553ba03866ffba636db331bd87362ece96043`) says: "The CANOE dataset is licensed under a Creative Commons Attribution 4.0 International Public License". The AWS registry entry for `arn:aws:s3:::canoe-data` also lists CC BY 4.0. `download.sh` re-checks the grant sentence on every run.
- **Format reference:**
  - pycanoe `DATA_REFERENCE.md` (SHA-256 `51d36525…`) says the first two rows hold a signed 16-bit encoder value in 0.01-degree units, with 512 beams and 378 range bins.
  - `pycanoe/utils/utils.py:load_sonar` reads `raw[:2,:].T.view(int16)` as bearings and `raw[2:,:]` as range x bearing data.
- **Privacy:** none. The frames are underwater acoustic echoes, and no camera, lidar or GNSS data is downloaded.

## Shape and conversion

- **Natural record:** one sonar ping, stored as one 512 x 380 8-bit grayscale PNG.
- **Decoding:** a strict stdlib decoder checks chunk CRCs, requires consecutive IDAT, rejects PLTE, tRNS and unknown critical chunks, requires the zlib stream to end exactly at 380 x 513 bytes, and undoes filters 0-4. All real files use filter 1.
- **Bearing rows:** rows 0-1 decode to an int16 table from -6500 to +6500 with non-uniform spacing of 20-48 units. The table is identical in all 567 frames and checked against the pinned SHA-256 `8d9829b38aa3586e06739654d0c5e22fd81576f893eeba0d580d6490eaf597b6`. The rows are dropped; an auxiliary series would only be 567 identical copies.
- **Payload:** rows 2-379 are written unchanged as raw uint8, row 0 being the nearest bin. There is no rescaling, warping or cropping.
- **Selection:** 567 keys are pinned in `scripts/pins.tsv` with size and MD5 ETag. In each sequence the frames sit at the centres of n = min(80, floor(span/10 s)) equal time bins and are at least 10 s apart. Seven sequences give 80 frames each; `canoe-2025-08-21-19-16` gives 7, because its sonar folder holds 984 frames over 71.97 s.
- **Degenerate frames:** the shared rule skips frames with fewer than 16 distinct codes or a single code above 90%. No frame was skipped. Duplicate payloads are fatal.

## Accepted output

- Series `oculus_m3000d_polar_frame_u8`: role primary, `native_numeric`, uint8.
- Samples: 567, each 193,536 values (shape [378, 512]).
- Primary values and bytes: 109,734,912.
- Download: 55,350,785 bytes in 567 PNGs (71,210-128,591 bytes each), plus the 290-byte licence.
- Codes present: 143 (0, 47, 59, 67, 73, 78, 83 … then every integer to 254). 255 never occurs; 254 is saturation.
- Distinct codes per frame: 141-143. The most common code covers 7.4-36.6% of a frame and is 47 in 547 frames, 59 in 73, 254 in 2. Pooled over all frames, code 47 is 20.7%.
- Per-sequence mean code:

  | site | sequences | mean code per sequence |
  |---|---|---|
  | lake | 4 | 61.5-66.8 |
  | reservoir | 3 | 87.1-88.8 |
  | short run | 1 | 104.1 |

- Aggregate SHA-256: `e4c75f15374cbcc5adfcfe8ddb89b9f346552879c20b6d29dc652a2ca8a4ff50`.
- Breadth (zlsim): verdict OK. The nearest family is downstream `video_luma_y_u8` at distance 0.0798, loss 0.355. Blender luma has loss 0.027 but distance 0.089, so it does not meet both redundancy thresholds.

## Judge checks

- **Gate:** `gate.py` passed with no warnings.
- **Verify:** I ran `verify.sh` myself. The self-test gave 213 round trips and 14 rejections, then "verify ok samples=567 skipped=0 bytes=109734912 sequences=8".
- **Local-only build:** `build.sh` and the build/verify Python make no network calls.
- **Independent decode:** my own stdlib PNG decoder reproduced 6 random samples byte-exactly. The bearing table matches the pycanoe layout.
- **Value checks:**
  - The 143-code ladder is the same in every sequence.
  - Row 0 averages 251-253 (native near-field ringing).
  - Far rows have 15-23% zeros, which are below-floor echo codes, not fill.
  - The centre beams show a smooth bump consistent with the denser centre beam spacing.
- **Near-duplicates:** frames kept next to each other in time (MAD 20-59, 8-27% equal values) are no more alike than random cross-sequence pairs (MAD 27-51, 12-18% equal).
- **Scope:** a live listing shows exactly 8 sequence prefixes, and the short sonar folder holds 984 frames spanning 71.97 s.
- **Rights:** I read the licence file and confirmed the AWS registry entry covers the bucket. No credentials appear in any script.
- **Novelty:** `novelty.py` found no URL, type, instrument or archive matches. The vocabulary shows comparable acoustic backscatter families (EM302 water column i8, sidescan u16, EM2040 seabed i16), hence `new_source`.
- **Discrepancy:** the builder summary quotes 55,352,341 downloaded bytes. The download log and manifest give 55,350,785 frame bytes plus 290 licence bytes. The mismatch appears only in the summary, not in any recipe file.
