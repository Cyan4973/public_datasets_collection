# NOAA GOES-18 ABI L2 ice concentration product quality indicator (uint32 PQI words)

Per-pixel product quality indicator (`PQI`) of the operational GOES-18
(GOES-West, 137 W) ABI Level-2 Cryosphere Ice Concentration and Extent
full-disk product `ABI-L2-AICEF` (2 km). Each sample is the complete
5424 × 5424 `PQI` grid of one full-disk product, stored as the file's own
uint32 bit-field words. Nothing is remapped. The fill word 0 stays in place,
including the HDF5 chunks over space that the writer never allocated. The
off-earth word `0x017FFFFE` also stays in place.

## Source

- Bucket: NOAA Open Data Dissemination (NODD) `noaa-goes18` on AWS, anonymous
  HTTPS:
  `ABI-L2-AICEF/{YYYY}/{DDD}/{HH}/OR_ABI-L2-AICEF-M6_G18_s…_e…_c….nc`.
  In 2025 the bucket holds one Mode-6 full-disk file per hour (5.9–7.0 MB).
- Product: "ABI L2 Cryosphere Ice Concentration", operational (`OE`,
  `Realtime`, `production_site` NSOF), platform G18, instrument FM3,
  algorithm package `OR_ABI-L2-ALG-AICE_v02r00.zip`, `product_version`
  v02r00.
- Scope: calendar 2025, days of year 001, 046, 091, 136, 181, 226, 271 and 316
  (every 45 days, 2025-01-01 to 2025-11-12). On each day the recipe takes the
  first scan of hour 18 UTC (all 8 start at 18:00:2x). That makes 8 samples.
  A ninth (DOY 361) would push the primary output past the 1 GB cap
  (9 × 117.7 MB), so the series stops at 8.
- `scripts/inventory.tsv` pins day, start code, key, size and the single-part
  MD5 ETag of every file. Its SHA-256
  (`62040bdc…6456cf`) and the 50,954,441-byte total are pinned in
  `scripts/aicef_pqi.py`. `discover.sh` rebuilds the inventory from the 8
  ListObjectsV2 pages. `download.sh` also writes a SHA-256 ledger
  (`downloads/<id>/sha256sums.txt`).

### Homogeneity choices

- One satellite (GOES-18 only, never G16 or G19). One product (full-disk
  AICEF, not CONUS or mesoscale), one grid and one variable. The sibling
  ice thickness/age product `AITAF` also carries a PQI. It was left out on
  purpose: it is a different bit layout from a different algorithm.
- One processing era and algorithm version. Build and verify fail if
  `algorithm_version`/`product_version` differ from v02r00. The version
  strings of all 8 files were checked by tail range reads before pinning.
  The 2022–2023 files (3-hourly cadence) are not used.
- One fixed UTC hour (18Z, about 09 local solar time at the sub-satellite
  point). The day/night, sunglint and solar-zenith bits depend on
  illumination, so a fixed hour keeps the illumination geometry a function
  of season only. 18Z was preferred over 21Z (local noon): a 21Z probe
  gave fewer distinct words (374 against 410) and a more dominant top word
  (42.7% against 36.8%).
- Only `PQI` is emitted. `IceConc` and `Temp` are uint16 packed values,
  `Mask` is int8 and `DQF` is uint16 0..3: none of them is a 32-bit
  quantity. `DQF` repeats bits 0–1 of PQI.

## PQI bit layout

PQI carries `flag_meanings` (37 names) and `number_of_qf_values = 37`. It
has no `flag_masks`, `flag_values` or `valid_range` attribute, and build
fails if one appears. The field boundaries below follow the order of the 37
names, anchored on the bit-numbered `Unused_Bit_N` names. The last column is
the share of non-fill pixels with the bit set in the DOY 001 18Z probe
(26,006,272 non-fill pixels).

The polarity and exact meaning of the single-bit flags are **not** verified.
Bits 5 and 7 are set in every non-fill pixel, and "Unused_Bit_15" is set in
264 pixels outside the off-earth word. So "bit set" does not simply mean
"condition present"; it is often "test not passed/not applied". Only the
bits 0–1 field is confirmed against the data (see below). Two empirical
facts hold in both probes: bit 23 and bits 25–31 are never set (build
enforces this), and bit 24 occurs only in the off-earth word. Byte 3 of the
words is therefore 0 or 1, while bytes 0–2 are fully used.

| bits | name(s) in flag_meanings order | set (DOY 001) |
|---|---|---|
| 0–1 | normal / nonretrievable / uncertain / bad_data (2-bit field, verified) | b0 13.9%, b1 99.9% |
| 2–3 | cloud_mask clear / probably clear / probably cloudy / cloudy (2-bit field) | b2 72.6%, b3 74.3% |
| 4 | day_night_qf | 28.1% |
| 5 | sunglint_qf | 100% |
| 6 | cloud_shadow_qf | 99.2% |
| 7 | off_earth_qf | 100% |
| 8 | solar_zenith_angle_qf | 11.4% |
| 9 | satellite_zenith_angle_qf | 11.4% |
| 10–12 | reflectance_band_2/3/5_qf | 26.7%, 25.0%, 25.5% |
| 13–14 | brightness_temp_band_14/15_qf | 24.5%, 11.4% |
| 15 | Unused_Bit_15 | 11.4% |
| 16–18 | surface in-land water / land / sea water / other (field values 0, 1, 4, 5, 6, 7 observed) | b16 91.4%, b17 19.8%, b18 98.2% |
| 19–22 | reflectance / NDSI / skin-temperature ice tests, visible tie-point qf | 97.9%, 99.9%, 100%, 99.9% |
| 23 | Unused_Bit_23 | 0 |
| 24 | read_input_qf | 11.4% (exactly the off-earth word) |
| 25–31 | Unused_Bit_25..31 | 0 |

The authoritative bit table is in the GOES-R Product User's Guide (PUG)
Volume 5 (L2+ products) and the AICE ATBD
(https://www.goes-r.gov/products/ATBDs/option2/Cryosphere_IceConcentration_v1.0_no_color.pdf).
The recipe does not depend on it, because the words are emitted unchanged.
The bits 0–1 field is confirmed against the data. In every probed file its
counts reproduce the file's own `number_of_normal_pixels`,
`number_of_nonretrievable_pixels` and `number_of_bad_data_pixels` exactly.
It also reproduces `number_of_uncertain_pixels` once the off-earth word is
excluded. Build and verify enforce these four equalities.

## License

The AWS Registry of Open Data entry for the NOAA GOES buckets
(`awslabs/open-data-registry/datasets/noaa-goes.yaml`, re-checked
2026-12-21) says: "NOAA data disseminated through NODD are open to the public
and can be used as desired. … NOAA requests attribution for the use or
dissemination of unaltered NOAA data. However, it is not permissible to state
or imply endorsement by or affiliation with NOAA." GOES-R products are works
of the U.S. Government (17 U.S.C. 105).

Caveat: every GOES-R L2 NetCDF file, these included, carries the
ground-segment boilerplate global attribute `license = "Unclassified data.
Access is restricted to approved users only."`. It is a legacy attribute,
contradicted by NOAA's own public, anonymous NODD distribution of exactly
these files. The accepted recipes
`noaa_goes18_abi_l2_acha_fulldisk_cloud_top_height_u16`,
`mpc_goes18_abi_cmi_c13_fulldisk_u16` and
`noaa_goes16_glm_lcfa_event_energy_u16` disclose the same attribute.
`check-downloads` prints a census of the attribute.

## Conversion

`scripts/aicef_pqi.py` imports the pure-stdlib HDF5 reader from the accepted
recipe `datasets/noaa_goes16_glm_lcfa_event_energy_u16/scripts/h5lite.py`
(not copied; its SHA-256 is recorded in `ingest_stats.json`). The accepted
ACHA recipe uses the same reader on GOES-R ABI L2 files. For each file:

1. Check the size, the HDF5 signature and the MD5 against the inventory.
   Check the lookup3 checksum of every HDF5 metadata block that is touched.
2. Check the global attributes: title, `platform_ID` G18, `orbital_slot`
   GOES-West, `instrument_ID` FM3, `scene_id` "Full Disk", `timeline_id`
   "ABI Mode 6", `spatial_resolution` "2.0km at nadir", producer identity,
   Conventions CF-1.7, `dataset_name` equal to the file name,
   `time_coverage_start` equal to the key's start code. Also check the
   algorithm and product version (v02r00).
3. Check the `PQI` attributes: `long_name`, `_FillValue` 0, `units` "1",
   `number_of_qf_values` 37, the exact `flag_meanings` string, and no
   packing or flag mask attributes. Check the datatype (little-endian
   unsigned 32-bit), dataspace (5424, 5424), filters (shuffle with element
   size 4, then deflate level 4), chunking (226 × 226, which tiles the grid
   exactly as 24 × 24 slots, with 400..576 chunks allocated, filter mask 0
   and no duplicates), and the Fill Value message (v3, 4-byte fill 0).
4. For each allocated chunk: zlib-inflate to 204,304 bytes, then undo the
   shuffle: the four 51,076-byte planes hold byte 0, 1, 2 and 3 of every
   word. Copy the chunk's rows into the C-order (y, x) grid. Unallocated
   slots keep the fill 0, which is what an HDF5 library returns for them.
   Write the 117,679,104-byte grid unchanged as 29,419,776 little-endian
   uint32 values.
5. Policy (fatal): fill fraction and fill + off-earth fraction ≤ 0.80, no
   single word above 0.80, ≥ 100 distinct non-fill words, no bit named
   unused set, and the four statistics equalities above.

Output: `samples/<id>/g18_abi_aicef_fd_pqi_word_u32/g18_aicef_pqi_s{start}.bin`,
with one index row per sample in `index/<id>/samples.jsonl`. Each row records
fill and off-earth counts, min/max of the stored words (min 0 is the fill;
`min_nonfill` is also given), distinct words, the top word and its share,
the bits 0–1 field counts, per-bit set counts, the allocated chunk count and
the file's own statistics.

Verification takes an independent route through the same files. It uses the
creation-order link index instead of the name index, and fills a 24 × 24
slot table by offset key. It un-shuffles arithmetically
(`b0 | b1<<8 | b2<<16 | b3<<24`), packs each chunk row (and the fill rows of
empty slots) with `struct`, and reads the values row by row with `struct`
instead of `array`. It byte-compares every sample, the index rows, the
ingest stats and the manifest totals. A synthetic self-test
(`scripts/selftest_aicef_pqi.py`) runs before download, build and verify. It
shuffles and deflates uint32 chunks on a small grid, leaves all-fill slots
unallocated and scrambles the chunk order. It also checks that malformed
chunk tables and inconsistent statistics are rejected.

## Size

8 samples × 29,419,776 values = 235,358,208 uint32 values, 941,432,832
bytes, behind 50,954,441 bytes of whole-file downloads. HDF5 offers no
single-variable projection short of remote chunk reads, so whole files are
fetched. PQI is about 3.2–3.4 MB of each 6 MB file, and the words compress
about 35× under shuffle + deflate. Downstream selection subsamples about
100 MB per family, so one or two samples already cover it. The 8 dates are
spread over the year so that the cloud and illumination bits vary.

## Realized output (build 2026-12-21)

8 samples, 235,358,208 values, 941,432,832 bytes; build and verify agree
byte for byte (aggregate SHA-256 `bf795735…ea32a3d`). Every sample has 524
allocated chunks and the same fixed space mask: fill 0 11.6028% and
off-earth `0x017FFFFE` 10.0609%, 21.6637% together. The top word is always
`0x7D00EE`.

| start (2025 DOY, 18Z) | distinct words | top-word share | min non-fill | normal px |
|---|---|---|---|---|
| 001 | 410 | 36.80% | `0x2C04F0` | 15,083 |
| 046 | 417 | 35.55% | `0x2C04F0` | 24,182 |
| 091 | 357 | 35.33% | `0x2D04B0` | 17,490 |
| 136 | 268 | 36.68% | `0x2D3CF0` | 6,732 |
| 181 | 270 | 38.76% | `0x2D3CF0` | 5,713 |
| 226 | 313 | 36.56% | `0x2D04F0` | 18,977 |
| 271 | 326 | 37.69% | `0x4100E0` | 44,462 |
| 316 | 369 | 40.16% | `0x6000E2` | 0 |

The max is always `0x017FFFFE`. DOY 316 has no pixel in quality class 0
(normal), which matches the file's own `number_of_normal_pixels = 0`. All
four quality-class counts match the file statistics exactly in every sample.
A whole sample compresses about 22–23× with `zstd -3`
(117.7 MB → 5.1–5.3 MB): this is a low-entropy, piecewise-constant
flag-word field.

## Probe observations (2026-12-21)

Full decodes of two pinned files, through both routes, byte-identical:

- DOY 001 18Z: 524 of 576 chunks allocated, 410 distinct words. Fill 0:
  3,413,504 (11.60%), off-earth `0x017FFFFE`: 2,959,900 (10.06%), together
  21.66%. Top words: `0x7D00EE` 36.8%, `0x7D00E2` 11.7%, `0x7D3CFF` 6.8%,
  `0x7E00EE` 3.9%. Bits 0–1 field: 15,083 normal, 562 nonretrievable,
  22,381,689 uncertain (2,959,900 of them off-earth), 3,608,938 bad_data.
  These match the file statistics exactly.
- DOY 181 18Z: 524 chunks, 270 distinct words. Identical fill and off-earth
  counts (fixed geometry). Top word `0x7D00EE` 38.8%. 5,713 normal pixels,
  again matching the file statistics.
- The fill and off-earth counts come from a fixed space mask; the remaining
  ~78% of the disk varies with cloud cover, illumination and the ice-test
  outcome. The surface-type and zenith-angle bits are largely static per pixel, so
  much of each word is fixed geography: a strongly piecewise-constant
  flag-word field.

## Exclusions

- Every other variable: `IceConc`, `Temp`, `Mask`, `DQF`, coordinates,
  angles, scalar statistics.
- All other hours and days. GOES-16, GOES-17 and GOES-19. The 2022–2023
  3-hourly files, `AICEC`/mesoscale products, and `AITAF`.

## Run

```
bash staging/noaa_goes18_abi_l2_aicef_ice_concentration_pqi_word_u32/download.sh
bash staging/noaa_goes18_abi_l2_aicef_ice_concentration_pqi_word_u32/build.sh
bash staging/noaa_goes18_abi_l2_aicef_ice_concentration_pqi_word_u32/verify.sh
```

`discover.sh` is only needed to rebuild the inventory.
