# ATLAS JetSet per-track silicon hit counts uint8 development

## Outcome

Accepted `cern_opendata_atlas_jetset_track_silicon_hit_counts_u8`. It holds two aligned native uint8 series: per-track pixel hit counts and SCT (silicon strip) hit counts for reconstructed charged-particle tracks in Geant4-simulated ATLAS ttbar jets at 13.6 TeV. The source is the JetSet flavour-tagging release on the CERN Open Data Portal.

No accepted recipe, registry row, ledger entry or downstream family holds collider track hit counts at any width. Local collider families cover generator status codes (u8), parton kinematics (f64), calorimeter voxel energies (f32), channel indices (u32), JADE drift-chamber raw hits (u16) and ColliderML hit z (f32). Downstream 8-bit CMS NanoAOD columns are ID flags and `Electron_lostHits`. Novelty is therefore `new_quantity` within an existing modality.

A draft series `GN2v01_trackOrigin` was dropped before judging. It is a model-predicted class code and a near-clone of `total_cloud_cover_okta_u8` (fdist 0.126, d_bf 0.029).

## Source and rights

- Record: CERN Open Data 93940, "ATLAS $t\bar{t}$ simulation for ML-based jet flavour tagging (JetSet)", DOI `10.7483/OPENDATA.ATLAS.QG8W.TO8P`, ATLAS-FTAG-2023-05. Type Dataset / Derived, Simulated.
- File: `mc-flavtag-ttbar-small.h5`, 3,055,139,850 B, `adler32:8d7e9098`. It is never fetched whole: the recipe HTTP-range-reads it from `opendata.cern.ch/eos/opendata/atlas/datascience/ATLAS-FTAG-2023-05/`.
- License: the record JSON reads `"license": {"attribution": "CC0-1.0"}`. The portal terms say: "All metadata and datasets in the CERN Open Data Portal are made available under the terms of the CC0 waiver." `download.sh` asserts the license field, the record identity, the file size and the checksum.
- Monte Carlo simulation; no personal data; anonymous access.

## Shape and conversion

- `/tracks` has shape (5,619,475 jets, 40 slots). It is a 76-byte compound with 36 members, stored in chunks of 2,048 x 40 with a DEFLATE-level-7-only filter pipeline (pinned exactly), indexed by a v1 B-tree of 2,744 chunks (inventory sha256 `c173067b…`, 2,553,481,239 compressed bytes).
- The recipe walks the metadata from range fetches (about 215 KB in 52 nodes), then range-fetches every 3rd complete chunk (indices 0, 3, …, 2742; 915 chunks; 852,000,306 B). Each chunk is inflated to 6,225,920 B.
- Members are re-parsed from the pinned datatype message: `numberOfPixelHits` uint8 @4, `numberOfSCTHits` uint8 @7, `valid` enum{FALSE=0,TRUE=1} @75.
- Only valid==1 records are kept, in jet-major then slot order, which is the publisher's descending lifetimeSignedD0Significance order. Valid slots always form a leading prefix (0 violations). Padding slots hold 0 at both offsets and are dropped.
- Bytes are copied raw as uint8 with no remap.
- A jet holds about 7.7 tracks, below the floor. Each sample is therefore the valid tracks of one stored chunk, following the same column-over-publisher-partition pattern accepted for row-group and day-file recipes.

## Accepted output

| series | samples | values = bytes | range | mode (share) | per-sample H0 |
| --- | ---: | ---: | --- | --- | --- |
| `pixel_hits_u8` | 915 | 14,249,512 | 0..11 | 4 (54.16%) | 1.89-2.01 bits |
| `sct_hits_u8` | 915 | 14,249,512 | 0..20 | 8 (47.72%) | 2.32-2.51 bits |

- Total: 1,830 samples, 28,499,024 values and bytes.
- Sample size: min 14,772, median 15,555, max 16,812 values.
- 1,873,920 jets, of which 1,057 have no valid track.
- Strict v2 verdict OK:
  - pixel: best_bf 4.08, nearest `hydromancer_hyperliquid_perp_orderbook_level_order_count_u8` (fdist 0.255, d_bf 0.18);
  - SCT: best_bf 3.27, nearest `total_cloud_cover_okta_u8` (fdist 0.238, d_bf 0.056, c_top3 0.14);
  - production gap 0.0% for both;
  - no redundant series, no sibling clones, no fill or interleave warnings.

## Judge checks

- `gate.py`: PASS with no warnings. `verify.sh`, run by me: `verify=ok`, jets 1,873,920, valid tracks 14,249,512. `build.sh` reads only `.data/downloads`, with no network calls or credentials.
- Independent decode: I wrote my own zlib inflate and offset-4/7 extraction where byte 75 == 1, and ran it on chunks 0, 300, 999, 1500, 2100 and 2742. Both series match the sample files byte for byte. I read the member offsets straight from the raw datatype message names in `node_37783877_4096.bin`, not from the recipe's parser.
- Physical sanity: pixel mode 4 (IBL + 3 barrel layers), SCT mode 8 (4 layers x 2 stereo sides), and pixel+SCT >= 7 on all but 0-8 tracks per chunk, consistent with ATLAS track selection.
- All-sample scan: lengths and min/max match the index in every one of the 1,830 rows. The pixel and SCT modes are the same in every sample. One stationary regime.
- Structure: close to memoryless. Order-1 conditional entropy is about 0.04 bits below H0, and slot or cross-member conditioning adds about 0.02-0.03 bits. This is low-entropy peaked material, but it is a genuine native detector quantity and Strict v2 measures it as distinct from the corpus.
- Rights: CC0 confirmed in the local record.json and on the live terms-of-use page.
- Novelty: `novelty.py` crashes on a malformed URL in an existing recipe (a tool bug). Run through a /tmp wrapper, it finds only this candidate for the record path and the distinctive terms, and 0 families for the type/instrument/archive queries. I checked the downstream CMS 8-bit families by hand.
- Nits (not blocking): the README caveat says the download-to-kept ratio is "about 20:1", but the realized ratio is about 30:1 (852.0 MB / 28.5 MB). The `semantic_meaning` ranges are labelled as 5-chunk probe values, while the full-build ranges are in the README.
