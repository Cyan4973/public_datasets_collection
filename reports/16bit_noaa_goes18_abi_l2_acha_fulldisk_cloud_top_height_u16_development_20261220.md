# GOES-18 ABI L2 ACHA full-disk cloud-top height uint16 development

## Outcome

Accepted `noaa_goes18_abi_l2_acha_fulldisk_cloud_top_height_u16`. It collects the operational GOES-18 (GOES-West) ABI Level-2 Enterprise Cloud Height Algorithm full-disk product `ABI-L2-ACHAF`: the 10 km `HT` cloud-top geopotential height, as the file's own stored uint16 packed codes.

This family is distinct from the accepted `mpc_goes18_abi_cmi_c13_fulldisk_u16`. That recipe holds a calibrated 2 km band-13 brightness-temperature image. This one holds a retrieved geophysical height on the 10 km grid, with fragmented clear-sky fill, smooth cloud decks and steep cloud edges. It is also distinct from `ncei_isccp_h_hxg_ir_cloud_top_pressure_codes_u8`, which is a different quantity, sensor and width. Strict v2 measured the breadth as OK. The nearest family is `tr_ood:hmi_v_dopplergram_code_i16` (fdist 0.391, d_bf 8.1%, c_top3 10.2%, gap 0.0%). There are no redundant series and no sibling clones.

## Source and rights

- Source: NOAA Open Data Dissemination bucket `noaa-goes18` (anonymous HTTPS), prefix `ABI-L2-ACHAF/2025/{DDD}/20/`.
- Product: "ABI L2 Cloud Top Height", G18 / FM3, Mode 6, `OE` / `Realtime` / NSOF, algorithm `OR_ABI-L2-ALG-ACH_v02r00.zip`, `product_version` v02r00. All of these are enforced in every file.
- Inventory: 179 files pinned in `scripts/inventory.tsv` by key, size and single-part MD5 ETag. The inventory SHA-256 is `8df48e58142091956712f2a5c9c36fddf7445ba42ac66a4ed9b59aefb68234ba`.
- Download size: 281,758,601 bytes. The SHA-256 ledger hashes to `1023adbf9d8f20d58fc6014aba5a89bfc6f638784b2d089f1e1f40e642eaab28`.
- License: the AWS Registry of Open Data entry `noaa-goes.yaml` covers the noaa-goes18 bucket. It reads: "NOAA data disseminated through NODD are open to the public and can be used as desired", with attribution requested and no implied endorsement. The files are also U.S. Government works (17 U.S.C. 105).
- Caveat, disclosed in the recipe: all 179 files carry the legacy ground-segment attribute "Access is restricted to approved users only". The accepted `mpc_goes18_abi_cmi_c13_fulldisk_u16` and `noaa_goes16_glm_lcfa_event_energy_u16` document the same attribute.

## Shape and conversion

Each natural record is one 10-minute full-disk scan file, and each sample is its complete 1086 × 1086 `HT` grid in C order (y, x). The decoder is the pure-stdlib `h5lite.py`, imported from `datasets/noaa_goes16_glm_lcfa_event_energy_u16`; its SHA-256 `9edb9719…` is recorded in the ingest stats.

- `HT` is stored as 36 chunks of 181 × 181, with shuffle then deflate level 4. The only steps are inflate, un-shuffle and chunk placement.
- The stored codes are written unchanged as little-endian uint16 (height = code × 0.30520370602607727 m). No scale is applied and nothing is widened.
- Fill 65535 stays in place.

Every file is checked against its own statistics. The non-fill count must equal `cloud_pixels` exactly, and the maximum and mean must agree with `maximum_cloud_top_height` and `mean_cloud_top_height`. Scope: odd days of 2025, the first scan at or after 20:00 UTC.

- 177 scans start at 20:00.
- On 2025-04-15 and 2025-07-22 the 20:00 scan is absent upstream, so the 20:20 and 20:10 scans are taken.
- DOY 313, 315, 317 and 319 have no hour-20 ACHAF object upstream. They are pinned as missing and not substituted.

## Accepted output

- Primary samples: 179 (1 series, `g18_abi_acha_fd_cloud_top_height_u16`)
- Primary values: 211,111,884 (1,179,396 per sample)
- Primary bytes: 422,223,768
- Fill codes: 79,540,817 (37.68%). Per sample: 32.94% min, 36.95% median, 44.88% max. About 21.5% of each grid is a constant off-disk mask; the rest is clear sky.
- Valid codes 0..59,153 (18.05 km). Per-sample maxima are 53,208..59,153. Each sample has at least 45,850 distinct codes, and the most common code covers at most 0.28% of a sample.
- Aggregate sample SHA-256: `512369312b01af74af5e4c40a8b77d8c40bd23cd238839b03f012ce2e79f2f3d`

## Judge checks

- `gate.py` PASS with no warnings: widths [16], median 1,179,396 values per sample.
- I re-ran `verify.sh`; it passed in 39 s. It decodes every file by an independent route and byte-compares all samples, index rows, stats and the manifest totals. The aggregate SHA-256 matches.
- The inventory, download-ledger and h5lite SHA-256 values all re-hash to their pinned values. `build.sh` reads only local files. No credentials or network code appear in any Python script.
- My own decode: h5lite only located the chunks; my inflate, un-shuffle and per-pixel placement of source files #17 and #120 reproduced the samples byte for byte.
- Byte inspection of samples 0, 45, 90, 135 and 178 with `struct`:
  - Median height 1.4–2.6 km, 90th percentile about 10 km, 99.9th percentile about 15 km.
  - The high byte takes 210–223 distinct values. Low-digit residues are uniform, so there is no quantization lattice.
  - Row lag-1 (median |d| 865 codes) matches column lag-1086 (969), so chunk placement is correct. Even and odd means are equal, so nothing is interleaved.
  - Consecutive scans share at most 0.16% of identical valid pixels, so there are no near-duplicates.
  - For samples 3, 77 and 150 the index fill count, min, max and `cloud_pixels` match the bytes.
- License: I fetched `noaa-goes.yaml` myself. The NODD grant is present and the noaa-goes18 bucket is listed. The in-file attribute census (179 of 179) is disclosed, following accepted precedent.
- Novelty: `novelty.py` found no URL or term matches for ACHA or cloud-top height in local recipes or downstream. `cloud_top_height_retrieval` is absent from the vocabulary. Strict v2 gives OK with no clones.
