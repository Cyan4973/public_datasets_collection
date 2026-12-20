# NOAA GOES-18 ABI L2 cloud top height, full disk 10 km (uint16 HT codes)

Retrieved cloud-top geopotential height from the operational GOES-18
(GOES-West, 137 W) ABI Level-2 Enterprise Cloud Height Algorithm (ACHA),
full-disk 10 km product `ABI-L2-ACHAF`. Each sample is the complete
1086 × 1086 `HT` grid of one full-disk scan, stored as the file's own uint16
packed codes: height = code × 0.30520370602607727 m. Fill (65535) stays in
place and marks both off-disk space and on-disk pixels without a
good-quality cloud retrieval.

## Source

- Bucket: NOAA Open Data Dissemination (NODD) `noaa-goes18` on AWS, anonymous
  HTTPS:
  `ABI-L2-ACHAF/{YYYY}/{DDD}/{HH}/OR_ABI-L2-ACHAF-M6_G18_s…_e…_c….nc`.
  Each file holds one 10-minute Mode-6 full-disk scan and is about 1.57 MB.
- Product: "ABI L2 Cloud Top Height", operational (`OE`, `Realtime`,
  `production_site` NSOF), platform G18, instrument FM3, algorithm package
  `OR_ABI-L2-ALG-ACH_v02r00.zip`, `product_version` v02r00.
- Scope: calendar 2025, every odd day of year (001, 003, …, 365), the first
  scan starting at or after 20:00 UTC (taken from the hour-20 prefix). That
  is 183 scheduled days, 179 of which are available:
  - 177 selected scans start at 20:00:2x. On two days the 20:00 scan is
    absent, so the 20:10 or 20:20 scan is taken.
  - DOY 313, 315, 317 and 319 (2025-11-09..15) are missing upstream. The
    bucket holds no ACHAF object at all for DOY 313–318 and only 12 hours of
    DOY 319. These days are pinned as missing and not replaced by other days.
- `scripts/inventory.tsv` pins day, start code, key, size and the single-part
  MD5 ETag of every file. Its SHA-256 and the 281,758,601-byte total are
  pinned in `scripts/acha_ht.py`. `discover.sh` rebuilds it from the 183
  ListObjectsV2 pages. `download.sh` also writes a SHA-256 ledger
  (`downloads/<id>/sha256sums.txt`).

### Homogeneity choices

- One satellite (GOES-18 only, never mixed with G16 or G19). One product: the
  10 km full-disk ACHAF, not the 2 km `ACHA2KMF` or the CONUS/mesoscale
  sectors. One fixed grid, one variable, one packing: the unit, scale,
  `valid_range` and fill code are checked in every file.
- One algorithm version: build and verify fail if
  `algorithm_version`/`product_version` differ from v02r00 in any file. The
  first and last scheduled files (DOY 001 and 365) were probed and match.
- A fixed 20:00 UTC slot (local noon is near 21:00 UTC at 137 W). ACHA is an
  infrared retrieval, so the day/night illumination of the disk does not
  change the regime. The fixed slot only removes diurnal sampling as a
  variable.
- `DQF` is not emitted. It would only be an auxiliary quality flag.

## License

The AWS Registry of Open Data entry for the NOAA GOES buckets
(`awslabs/open-data-registry/datasets/noaa-goes.yaml`, re-checked
2026-12-20) says: "NOAA data disseminated through NODD are open to the public
and can be used as desired. … NOAA requests attribution for the use or
dissemination of unaltered NOAA data. However, it is not permissible to state
or imply endorsement by or affiliation with NOAA." GOES-R products are works
of the U.S. Government (17 U.S.C. 105).

Caveat: every GOES-R L2 NetCDF file, these included, carries the
ground-segment boilerplate global attribute `license = "Unclassified data.
Access is restricted to approved users only."`. It is a legacy attribute,
contradicted by NOAA's own public, anonymous NODD distribution of exactly
these files. The accepted recipes `mpc_goes18_abi_cmi_c13_fulldisk_u16` and
`noaa_goes16_glm_lcfa_event_energy_u16` disclose the same attribute.
`check-downloads` prints a census of the attribute.

## Conversion

`scripts/acha_ht.py` imports the pure-stdlib HDF5 reader from the accepted
recipe, `datasets/noaa_goes16_glm_lcfa_event_energy_u16/scripts/h5lite.py`
(not copied; its SHA-256 is recorded in `ingest_stats.json`). For each file:

1. Check the size and MD5 against the inventory, and the lookup3 checksum of
   every HDF5 metadata block that is touched.
2. Check the global attributes: title, `platform_ID` G18, `orbital_slot`
   GOES-West, `instrument_ID` FM3, `scene_id` "Full Disk", `timeline_id`
   "ABI Mode 6", `spatial_resolution` "10.0km at nadir", `production_site`
   NSOF, `production_environment` OE, `production_data_source` Realtime,
   Conventions CF-1.7, `dataset_name` equal to the file name,
   `time_coverage_start` equal to the key's start code. Also check the
   algorithm and product version (v02r00).
3. Check the `HT` attributes: units m, `standard_name`
   geopotential_height_at_cloud_top, `_FillValue` 65535, `scale_factor`
   0.30520370602607727, `add_offset` 0, `valid_range` [0, 65530]. Check the
   datatype (little-endian unsigned 16-bit), dataspace (1086, 1086), filters
   (shuffle, then deflate level 4), and chunking: exactly 36 chunks of
   181 × 181 with filter mask 0, tiling the grid once.
4. For each chunk: zlib-inflate, un-shuffle (low-byte plane, then high-byte
   plane), and copy its rows into the C-order (y, x) grid. Write the
   2,358,792-byte grid unchanged as 1,179,396 little-endian uint16 values.
   No scale is applied and nothing is widened.
5. Policy (fatal): fill fraction ≤ 0.80, ≥ 1,000 distinct valid codes, no
   code in 65531..65534, maximum code ≥ 26,215 (about 8 km; a full disk
   always contains deep convection).
6. Cross-check against the file's own statistics, which are computed over
   good-quality cloudy pixels. The number of non-fill codes must equal the
   `cloud_pixels` scalar exactly. Max code × scale must be within one code of
   `maximum_cloud_top_height`, and mean × scale within 1 m of
   `mean_cloud_top_height`. Probe results: DOY 001 had 714,630 equal to
   714,630, max 17,158.86 m against 17,158.97 m, and mean 4,150.439 m
   against 4,150.443 m. DOY 365 agreed the same way.

Output: `samples/<id>/g18_abi_acha_fd_cloud_top_height_u16/g18_achaf_ht_s{start}.bin`,
with one index row per sample in `index/<id>/samples.jsonl`. Each row records
`fill_count`, `fill_fraction`, min/max, distinct codes and the file's
`cloud_pixels`.

Verification takes an independent route through the same files. It uses the
creation-order link index instead of the name index, fills a 6 × 6 chunk
slot table by offset key, un-shuffles arithmetically
(`lo | hi << 8`) and packs with `struct`, and reads values with `struct`
instead of `array`. It byte-compares every sample, the index rows, the
ingest stats and the manifest totals. A synthetic self-test
(`scripts/selftest_acha.py`) runs before download, build and verify. It
shuffles and deflates the chunks of a synthetic grid, scrambles their order,
and checks that malformed chunk tables are rejected.

## Size

Realized (build and verify 2026-12-20): 179 samples × 1,179,396 values =
211,111,884 uint16 values, 422,223,768 bytes, behind 281,758,601 bytes of
whole-file downloads. HDF5 offers no single-variable projection short of
remote chunk reads, so whole files are fetched; HT is most of each file.

- Fill (65535): 79,540,817 values, 37.68% of the total; per sample
  32.94% min, 36.95% median, 44.88% max. Well under the 80% limit.
- Valid codes 0..59,153 (18.05 km). Per-sample maxima range from 53,208 to
  59,153 (16.2-18.1 km), which fits tropical deep convection.
- At least 45,850 distinct codes per sample. The most common code covers
  at most 0.28% of a sample.
- Aggregate sample SHA-256 `512369312b01af74af5e4c40a8b77d8c40bd23cd238839b03f012ce2e79f2f3d`.
  The download SHA-256 ledger (`sha256sums.txt`) hashes to
  `1023adbf9d8f20d58fc6014aba5a89bfc6f638784b2d089f1e1f40e642eaab28`.
- Two scans are not at 20:00 because that scan is absent upstream:
  2025-04-15 (20:20) and 2025-07-22 (20:10).

## Probe observations (2026-12-20)

- DOY 001 20:00 scan: fill 39.4% (253,424 off-disk pixels plus 211,342
  on-disk pixels without a good-quality retrieval), valid codes 0..56,221
  (17.2 km), 47,690 distinct codes.
- DOY 365 20:00 scan: fill 38.1%, valid codes 0..55,274, 47,597 distinct.
- DOY 196 20:00 scan (screener probe): fill 34.2%, max 53,975.
- Off-disk space is a constant 253,424-pixel mask (21.5% of the grid). The
  remaining fill follows clear-sky regions and varies by scene. The cloud
  field is spatially smooth inside cloud decks, with steep edges at cloud
  boundaries.

## Exclusions

- Every other variable: DQF, coordinates, angles, scalar statistics.
- All other scans and days. GOES-16, GOES-17 and GOES-19. `ACHA2KMF`,
  `ACHAC` and `ACHAM`.

## Run

```
bash staging/noaa_goes18_abi_l2_acha_fulldisk_cloud_top_height_u16/download.sh
bash staging/noaa_goes18_abi_l2_acha_fulldisk_cloud_top_height_u16/build.sh
bash staging/noaa_goes18_abi_l2_acha_fulldisk_cloud_top_height_u16/verify.sh
```

`discover.sh` is only needed to rebuild the inventory.
