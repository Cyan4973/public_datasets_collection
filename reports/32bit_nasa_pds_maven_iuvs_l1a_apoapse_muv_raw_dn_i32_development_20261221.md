# MAVEN IUVS L1A apoapse MUV raw DN int32 development

## Outcome

Accepted `nasa_pds_maven_iuvs_l1a_apoapse_muv_raw_dn_i32`: raw onboard-binned detector DN cubes from the MUV channel (about 180-340 nm) of MAVEN's Imaging Ultraviolet Spectrograph (IUVS, LASP), recorded during dayside apoapse disk scans of Mars.

This is the first IUVS material in the corpus, locally or downstream. The other MAVEN recipes (NGIMS neutral counts u32, ROSE TNF f64, STATIC epochs i64) are different instruments and quantities. The nearest family in Strict v2 is `nasa_pds_juno_uvs_edr_analog_count_rate_i32` (fdist 0.253, d_bf 41%), which is not a clone.

## Source and rights

- Archive: NASA PDS Atmospheres Node, PDS4 bundle `iuvs_raw_bundle` (urn:nasa:pds:maven.iuvs.raw), collection `l1a/disk`, product version `v13_r01`.
- Access: anonymous HTTPS. For each of 128 pinned files, one HTTP 206 byte range `[0, 2880 + 4*NAXIS3*133*15)` fetches the primary header plus the unpadded int32 data, and the PDS4 label `<stem>.xml` is fetched alongside it. Whole ~10 MB files are never downloaded.
- Pinning: `files.tsv` (SHA-256 `d3e246dc…cfcf`) pins, for each file, the month, stem, orbit, CAPTURE time, NAXIS3, header and slice sizes, 2880-byte header SHA-256, and label size and SHA-256. `slices.sha256` is written after download and enforced by `build.sh`.
- License: CC0-1.0 under the NASA science-data license (science.data.nasa.gov/about/license): "Unless the data file is marked with a restrictive notice or license, data that is provided from a NASA-led mission ... are licensed as Creative Commons Zero." MAVEN is a NASA Mars Scout mission. The PDS4 label carries no rights element. The FITS COMMENT cards ask users to contact the PI and to acknowledge the team and version, a courtesy request. This is the same basis as the accepted NGIMS and Juno UVS PDS Atmospheres recipes.

## Shape and conversion

Each natural record is one L1A observation file. The sample is its complete primary HDU: a BITPIX 32 cube `[NAXIS3 integrations][133 spatial bins][15 spectral bins]`, with the label saying "Last Index Fastest" and axes Time/Line/Sample. It is read big-endian and written unchanged as little-endian int32. Nothing is scaled, clipped or reordered, and BSCALE/BZERO are forbidden.

One observing regime is pinned and re-checked on every slice by download, build and verify:

- `XUV` MUV, `BIN_TBL` 'LINEAR 0,18 linear_0074'
- spectral offset 206 with 34 px per bin; spatial offset 103 with 6 px per bin
- `INT_TIME` 0.4 s, `MCP_VOLT` 595.482 V, `N_FILL` 0, `BLANK` -1 (which never occurs)
- NAXIS3 of at least 20

Every sample has OBS_ID 8266. FUV and dark files, other binning tables and gains, and the nightside 800 V mode are excluded.

Selection (`discover.py`) works month by month from 2020-06 to 2025-12. Each month's time-ordered file list is split into 3 segments, and in each segment headers are probed from the middle outward until one matches the regime. The rule is by regime and time only, never by content.

A structurally valid file is withheld, not repaired, if it has BLANK or negative values, fewer than 256 distinct values, or one value covering more than 50% of the cube. One file was withheld: the 2020-11 orbit 12830, a 32-integration stub with 242 distinct values.

## Accepted output

- Pinned files: 128. Withheld: 1. Samples: 127.
- Orbits: 127 distinct, 12900-24278, over 44 months from 2020-12 to 2025-08 (41 months with 3 files, 1 with 2, 2 with 1).
- Primary values: 41,837,145. Primary bytes: 167,348,580. Download: 177,508,488 bytes.
- Sample size: minimum 65,835, median 347,130, maximum 480,795 values.
- Value range: global maximum 755,712. 105 of 127 cubes exceed 65,535, as do 4,246,880 values (10.2%). Odd values: 0.
- Aggregate decoded SHA-256 (sample files concatenated in sorted path order): `a7f492790ed1c108d222e239940af63761bfa5882823971c544246a15b94e396`
- Strict v2 verdict: OK. Own best_bf is 3.14 (top operation `zl.divide_by_gcd`) and gap_pct is -4.68. Nearest is Juno UVS analog count rate, fdist 0.2528. No redundant, sibling-clone, fill or interleave warnings.

## Judge checks

- `gate.py`: PASS, no warnings, a single 32-bit width.
- `verify.sh`, run by me: selftest ok, then all 127 samples re-derived from their slices by the independent struct-based verifier and byte-compared. Index statistics, withheld set, stray-file check and manifest totals all match.
- Bytes: I decoded 7 samples spread over 2020-2025 with `struct`.
  - Lattice: values with bit length up to 14 are multiples of 2, and each further bit adds one trailing zero (onboard decompression, about 13 significant bits). This holds in every sample.
  - Order: the 15-bin spectral profile repeats along the fastest axis. Mean absolute difference at lag 1 is about 13.4k vs about 1.0k at lag 15, which confirms native detector-frame order (133 x 15 binned frame per integration, as in the accepted IRIS FUV frame precedent), not interleaved components.
  - Width: bright cubes use bits 17-20.
  - Background cubes: about 7 cubes are nightside or off-disk background (median about 292, flat spectrum, 377-925 distinct values). They are natural content in the same regime and not degenerate (top value at most 2.1%).
  - Saturation: no ceiling pile-up; at most 2% of any cube is at or above 700k.
  - Duplicates: none (first-40-KB SHA-256 is unique per sample).
- Rights: I fetched the NASA license page, read a PDS4 label (no restrictive element) and the FITS COMMENT cards (courtesy only). A credentials grep of all scripts finds nothing. `build.sh` reads local files only.
- Novelty:
  - `novelty.py --terms iuvs apoapse 'imaging ultraviolet'`: no matches outside this candidate.
  - `--instrument IUVS`: 0.
  - `--url` crashed on a malformed URL in another recipe (a tool bug, not this candidate). A direct manifest grep of the host finds only Juno UVS (jnouvs_2001), a different instrument and quantity.
  - Five 32-bit raw_space_frame families already exist, so the label is `new_source`, not `new_modality`.
- Notes:
  - The builder's summary said "up to 721,536", but the realized global maximum is 755,712. The recipe files do not repeat the wrong figure.
  - The manifest's representation_notes quote authoring-probe values (max 438,272, 16% above 65,535), labelled as probes. The realized figures are in the README "Realized build" paragraph and above.
