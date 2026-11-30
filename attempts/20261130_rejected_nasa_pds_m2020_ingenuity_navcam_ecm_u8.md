# nasa_pds_m2020_ingenuity_navcam_ecm_u8

- **Status:** rejected
- **Date:** 2026-11-30
- **Source:** PDS Imaging Node `mars2020_helicam` bundle (DOI 10.17189/1522845), https://planetarydata.jpl.nasa.gov/img/data/mars2020/mars2020_helicam/
- **Target:** 8-bit raw companded DN of the Ingenuity HELI_NAV nadir navcam, Lossless ECM products, one 480x640 frame per sample

## What was done
- Selected 438 frames from the collection inventory: `luj` Lossless only, highest version per LID, at most 12 frames per (sol, flight) at centred even spacing. Labels, IMG files and the inventory were fetched (158 MB).
- Build copied each `Array_2D_Image` unchanged, using the label offset. All label and VICAR layout checks pass.
- The altitude rule (below 1.0 m) dropped 91 frames. The saturation, constancy and DN-0 rules dropped none.
- Realized output: 347 samples, 106,598,400 bytes, 32 flights. verify.sh and gate.py pass.

## Why it failed
`tools/autocollect/zlsim.py gate` returned WEAK (redundant). The nearest family is the accepted `nasa_pds_voyager_iss_saturn_raw_u8:vg2_issn_saturn_raw_dn_u8`, at percentile distance 0.0445 (threshold 0.05) with compression loss 0.0. The Voyager compressor does exactly as well on these frames as their own trained compressor.

The next closest families are not redundant:

| family | distance | loss |
|---|---|---|
| downstream `video_luma_y_u8` | 0.059 | 0.185 |
| JunoCam perijove framelets | 0.073 | 0.014 |
| `ebsd_kikuchi_pattern_u8` | 0.075 | 0.001 |
| `cov_hillshade` | 0.090 | 0.002 |

The screener instructed not to rescue the family by changing the sample selection.

## Reusable
- `scripts/heli.py`: PDS4 label parser for HELI_NAV ECM. It handles nil `start_date_time` and reads altitude from HELI_M_FRAME relative to HELI_G_FRAME.
- The `luj` vs `a0j` split: `a0j` products are JPEG-compressed according to their labels.
- About 0.266 m is the ground mount height used for on-ground detection.
- Flights 30, 36 and 37 have only ground frames at the selected positions.

## Retry condition
Only if the zlsim library or thresholds are recalibrated so that the Voyager ISS raw-DN u8 family is no longer compression-equivalent, or if the Voyager family is removed from the corpus.
