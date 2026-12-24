# NOAA OCM Oregon Leica ALS60 lidar AGC (User Data) uint8 development

## Outcome

Accepted `noaa_ocm_olc_leica_als60_lidar_agc_user_data_u8`, which emits one primary series:
- `als60_agc_user_data_u8`: the native 8-bit LAS 1.4 User Data byte of every return, which in these deliveries carries the per-pulse receiver automatic-gain-control (AGC) code of a Leica ALS60 Phase II airborne laser scanner.

The quantity is new to the corpus. Accepted recipes from the same NODD bucket emit topobathy classification, VQ-880G intensity, USVI z, and SPL100/SHOALS GPS time, all from other projects. The only other lidar User Data family, `geobasis_nrw_3dm_als_fullwave_echo_pulse_width_u8`, carries a different quantity: Riegl-style echo pulse width.

## Source and rights

- **Source:** NOAA Office for Coastal Management Digital Coast, public NODD S3 bucket `noaa-nos-coastal-lidar-pds`, anonymous HTTPS, `laz/geoid18/`. Two projects:
  - 8788, 2011 USFS/EPA Lidar: Blue River (InPort 57800), PDRF 6, 265 COPC tiles;
  - 6311, 2013 DOGAMI Oregon Lidar: Clackamol (InPort 49935), PDRF 7, Delivery_1 (282 tiles) and Delivery_2 (354 tiles).
- **Sensor:** the pinned ISO 19115 metadata state a Leica ALS60 (Phase II) in a Cessna Caravan 208B flown by WSI. The 8788 metadata adds: "The sensors operate with Automatic Gain Control (AGC) for intensity correction."
- **Pins:** every tile in `sources.tsv` is pinned by key, Content-Length, S3 ETag, LAS header facts, chunk-table pointer, prefix chunk/point/byte counts, and SHA-256 of the header block and of the tail. The two metadata XMLs are pinned by size and SHA-256.
- **License:** the AWS Open Data Registry entry says "NOAA data disseminated through NODD are open to the public and can be used as desired", with attribution requested and no endorsement allowed. Both ISO files read "Access Constraints: None", and their use constraints are only disclaimers. This is the same basis as the accepted bucket recipes.

## Shape and conversion

- **Natural record:** one COPC tile. The sample is its leading whole COPC chunks: the smallest run of chunks holding at least 1,250,000 points, between 29 and 811 chunks. This is a full-density, spatially compact part of the tile, because these files store leaves first. It follows the accepted leading-chunk precedent of `opentopography_ca21_saltferrum_sfm_point_normal_i8`, and keeps the download at 653 MB instead of 4.82 GB.
- **Decode:** `tools/laz/laszip.py` decodes LASzip compressor 3 (POINT14 v3, plus RGB14 v3 for 6311) at each chunk's full point count. The build then takes `records[17::rlen]` (User Data) unchanged, in stored chunk order, and writes one raw uint8 file per tile, never concatenated.
- **Selection:** content-blind. Objects of at least 15 MB, key-sorted, at evenly spaced ranks: 36 tiles from 8788, 18 from 6311 D1 and 18 from 6311 D2.
- **Exclusions** (missing-value policy at tile level, documented in `excluded.tsv`):
  - all of 6311 Delivery_3, where whole flightlines carry User Data 0 or 255 (no AGC written) in 11 of 86 surveyed tiles;
  - one D2 border tile (45122B4421) with the same lines, replaced by the previous key.
- **Semantics:** inferred, not labelled by NOAA, WSI or DOGAMI. The supporting evidence is:
  - NERC-ARF Leica notes: the 8-bit AGC is recorded per pulse, typical values 110-180;
  - the Leica ALSPP option to output the AGC value into a LAS point field;
  - the stepped code lattice;
  - the judge's per-pulse and time-order analysis below.

## Accepted output

| | |
|---|---|
| Samples | 72 (36 from 8788, 18 from 6311 D1, 18 from 6311 D2) |
| Primary values and bytes | 91,150,261 (8788: 45,521,558; D1: 22,945,549; D2: 22,683,154) |
| Smallest sample | 1,250,034 values |
| Median sample | 1,260,839 values |
| Largest sample | 1,292,212 values |
| Value range | 137..184 (8788: 137-175; D1: 138-167; D2: 139-184) |
| Distinct codes per tile | 11-44 |
| Download | 653,007,875 prefix + 1,656,820 tail bytes, plus 121,854 metadata bytes |

Strict v2 verdict is OK:
- best_bf 6.45, top op `zl.delta_int`, production gap -2.04%, mode share 0.39;
- nearest family `hf_gpt_oss_20b_mxfp4_e8m0_block_scales_u8` at fdist 0.370, d_bf 0.096, c_top3 0.096;
- no redundant-series, sibling, fill or interleave warnings.

## Judge checks

- **gate.py** passed with no warnings.
- **verify.sh** passed when re-run by the judge (72 samples, 91,150,261 values). It decodes each tile independently from a sparse reconstruction through `laszip.iter_chunks` and byte-compares every sample.
- **Build logs:** all 72 tiles report bad_ret=0, and the download-time full-prefix decode check passed for all 72.
- **build.sh** reads only local `.data` files and makes no network calls.
- **Byte inspection** of all 72 samples with stdlib Python:
  - sizes equal `value_count`; 72 unique SHA-256 values;
  - H0 1.93-4.06 bits, H1 0.61-1.56 bits, zlib 5-13x;
  - no 0/255 values; the stepped preferred-code lattice is visible in the histograms.
- **Full-record decode** of 8788_BR_107, 6311_D1_44122H7325 and 6311_D2_45122C1103:
  - all returns of a pulse share the User Data value (0 of about 3.6 M multi-return pulses differ);
  - in GPS-time order within a flightline about 98% of changes are ±1 steps;
  - correlation with scan angle is about 0 and with intensity at most 0.30;
  - this is consistent with a per-pulse gain-control staircase, not a geometry, flag or ID field.
- **Rights:** the judge fetched the AWS registry YAML and read both pinned ISO files' Access and Use Constraints. No credentials appear in any script; the only "token" text is the public S3 pagination cursor.
- **Novelty:**
  - `novelty.py --terms` finds no lidar AGC family;
  - `--type`, `--instrument` and `--archive` return 0 matches each;
  - `--url` crashes on this host (IPv6 parse error), so the judge grepped `datasets/`, the registry and the ledger instead: no use of `geoid18/8788`, `geoid18/6311` or InPort 57800/49935.
- **Non-blocking notes:**
  - The manifest description quotes "about 9-40 codes ... 137-189 (probe and STAC statistics)". The realized output is 11-44 codes and 137-184; 189 is the 8788 STAC statistic over all tiles.
  - Point order is COPC spatial order, not acquisition order.
  - 8788 and 6311 sit at slightly different operating points in the same code band. The judge treats them as one regime.
