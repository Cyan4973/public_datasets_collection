# Sentinel-3A OLCI L2 LFR integrated water vapour, native uint8

`mpc_sentinel3_olci_lfr_iwv_water_vapour_u8` collects the `IWV` raster from
24 complete Sentinel-3A OLCI Level-2 land, full-resolution (OL_2_LFR)
granules. Each one is a land-dominated daytime 3-minute frame. The recipe
takes two granules per calendar month from 2025-12 to 2026-11, from two of
three longitude sectors. Each granule becomes one sample. The data comes from
the Microsoft Planetary Computer mirror of the ESA products.

## Material

- **Quantity:** `IWV`, "Integrated water vapour column above the current
  pixel". This is the total-column atmospheric water vapour that the ESA
  OLCI land processor retrieves from the 900 nm absorption band (Oa19)
  against the 885 nm reference band (Oa18). It is the only science variable
  of its own product member, `iwv.nc` (title "OLCI Level 2 LAND Product,
  Integrated Water Vapour Data Set").
- **Encoding (producer-native):** HDF5 `uint8`, CF-packed:
  - `scale_factor` = float32 `0x3e999999` (0.29999998). The screener
    expected `0x3e99999a`, but the files actually store `0x3e999999`. All 48
    pinned files were checked.
  - `add_offset` = 0.0
  - `_FillValue` = 255
  - `units` = `kg.m-2`

  Physical value = code × 0.29999998 kg/m² for codes 0..254 (0..76.2
  kg/m²). The recipe **keeps the codes unchanged**: no scaling, no fill
  substitution, no remapping.
- **Fill:** code 255 marks pixels with no retrieval: cloud, open or inland
  water, invalid radiometry. These pixels are kept in place. The content
  rule below bounds the fill per granule. On the probe granule (2026-02-02
  Sahara/Libya, s3:land 96) fill was 4.35 %, valid codes ran from 5 to 240
  (99.98 % of valid pixels within 8..60, 99.9999 % within 5..75, and a
  handful of isolated outliers up to 240), and the modal
  code 24 covered 7.1 %.
- **Sample:** one granule is the full `[rows][4865]` raster (rows = 4090 or
  4091, as stored), C order, 1 byte per value, about 19.9 MB per sample. It
  is never tiled or cropped (collect, don't prepare).
- **Homogeneity:**
  - one variable (`IWV`) with one scale, offset and fill, checked on every
    file
  - one platform (Sentinel-3A) and one producer (PS1)
  - one processor (`IPF-OL-2 06.21`), one timeliness (NT) and one FR
    geometry
  - Two processing baselines occur: `OL__L2L.003.00.01` (39 files) and
    `.003.00.02` (9 files, 2026-10 to 2026-11). Both run the same IPF
    version with identical IWV attributes, and validation accepts only these
    two.
  - Excluded: Sentinel-3B, the WFR (marine) product's IWV, and the
    `IWV_unc` uncertainty variable that sits in the same file.

## Selection (discover.sh, 2026-12-24)

`discover.sh` runs one STAC search per calendar month from 2025-12 to 2026-11
on `sentinel-3-olci-lfr-l2-netcdf`, with these filters:

- platform Sentinel-3A
- `sat:orbit_state` descending (daytime)
- `s3:land >= 60`
- client-side: NT timeliness, an href ending `_PS1_O_NT_003.SEN3/iwv.nc`,
  iwv `s3:shape [4090|4091, 4865]`, MD5 and size present, and a bbox that
  does not cross the antimeridian

Each item goes into a longitude sector by the centre of its bbox: **AMER**
[-180, -20), **AFR_EUR** [-20, 60) or **ASIA_AUS** [60, 180]. Each month
uses two sectors. The skipped sector rotates (AMER, AFR_EUR, ASIA_AUS), so
each sector gets 8 slots spread over the seasons. Within a slot, items are
ranked by (`s3:land` descending, `eo:cloud_cover` ascending, item id), and
ranks 1 and 2 are pinned. Between 6 (2026-01 AMER) and 275 items were
eligible per slot. Discovery confirmed by HEAD request that blob
Content-Length and Content-MD5 match the STAC `file:size` and
`file:checksum`. A 64 KiB header range read on each of the 48 files
confirmed the baseline, processor, institution, title, IWV dtype,
attributes, chunking (1364×1622, 9 chunks) and filters.

**Why `s3:land >= 60` and not `>= 80`:** with `>= 80` the 2026-01 AMER slot
has a single eligible item, because southern-hemisphere summer frames in the
Americas are cloudy. Rank 1 is still the highest-land frame, and all 24 rank-1
frames have `s3:land >= 85`. The per-granule valid-share rule, not the
STAC filter, is what bounds fill.

Realized rank-1 regions: Sahara and Sahel (AFR_EUR, 7), the Kalahari (AFR_EUR, 1), central Australia (ASIA_AUS, 6), Turkmenistan and Iran
(ASIA_AUS, 2), Brazilian cerrado (AMER, 5), and the US Great Plains and
Southwest (AMER, 3). Selection favours clear land, so arid and semi-arid
regimes dominate. Humid tropical frames are mostly cloud and fall below the
land threshold.

## Content rule

The rule is identical in `build.sh` and `verify.sh` and is computed on the
stored codes:

- valid (code ≠ 255) share ≥ 0.30, so fill is at most 70 %, below the
  gate's 80 % one-value warning
- modal-code share, fill included, ≤ 0.70
- at least 20 distinct valid codes

For each slot, the rank-1 granule becomes the sample if it passes. If it
fails, the rank-2 backup is used if it passes. Otherwise the slot stays
empty. At least 22 of the 24 slots must yield a sample. Rejected candidates
are listed in `filtered/<id>/build_summary.json` with their statistics,
together with the overall fill share.

Sizing: 24 × about 19.9 MB ≈ 478 MB, well under the 1 GB cap. If every rank-1
granule passes (twenty 4091-row and four 4090-row rasters), the total is
477,645,700 bytes, the value in the manifest. The build confirms or corrects
this. The download is 48 files, 543,962,041 bytes; the rank-1 files account
for 274,581,283 of them.

**Realized build (2026-12-24):** all 24 rank-1 granules passed the rule (0
backups used, 0 empty slots). Output: 24 samples, 477,645,700 bytes,
matching the manifest. Per-granule valid share ranged from 0.846 to 0.967.
The overall fill (code 255) share was 5.57 %. Distinct codes per granule ran
from 229 to 255. Pooled over all samples, the code histogram was:

| codes | share |
|---|---|
| 0–15 | 3.6 % |
| 16–31 | 21.5 % |
| 32–47 | 19.5 % |
| 48–63 | 12.5 % |
| 64–79 | 11.2 % |
| 80–95 | 8.4 % |
| 96–111 | 7.0 % |
| 112–127 | 4.2 % |
| 128–159 | 4.8 % |
| 160–239 | 1.7 % |
| 240–254 | 0.07 % |
| 255 (fill) | 5.57 % |

So the field covers about 0–60 kg/m², with a tail above that. The modal value
was fill in 17 granules (at most 15.4 %) and a valid code in the other 7 (at
most 9.2 %). The zlib-6 ratio per sample ranged from 1.76× to 3.57×.

## Scripts

- `discover.sh` plus `scripts/select_granules.py`: metadata-only selection
  (STAC search and blob HEAD) that produced the pins.
- `download.sh`:
  1. Gets a fresh anonymous Planetary Computer SAS on each run and each
     retry. The token expires after about a day and is never logged.
  2. Runs resumable `curl -C -` with stall-based limits for each pinned
     `iwv.nc`.
  3. Checks each file for exact size and MD5.
  4. Validates each file with `scripts/iwv.py validate`: product_name,
     title, baseline, processor, institution, uint8 type, shape, chunking,
     shuffle+deflate, chunk count, `_FillValue`, scale bits, offset, units
     and long_name.
- `build.sh`:
  1. Runs a synthetic self-test: a two-level v1 chunk B-tree with reversed
     leaves, deflate chunks and edge chunks on both axes, checked
     byte-exact. The test also covers the filter-mask skip, the chunk-length,
     missing-chunk and shuffle-size failures, and the content-rule
     boundaries.
  2. Decodes the files with `scripts/h5lite.py` (copied unchanged from the
     accepted LQSF recipe) and `scripts/iwv.py`.
  3. Writes `samples/<id>/olci_lfr_iwv_code_u8/<item_id>.bin` and
     `index/<id>/samples.jsonl`. Each index row holds the shape, fill
     count, valid share, distinct codes, modal code and share, min/max
     valid code, the sum of valid codes, slot, region, baseline and sha256.
- `verify.sh`: `scripts/verify_iwv.py` works on a second path:
  1. Looks up `IWV` through the creation-order link index.
  2. Re-checks the attributes.
  3. Inflates every chunk with a streaming decompressor and compares each
     valid chunk row with the sample.
  4. Recomputes the statistics with `collections.Counter` (the build uses
     `bytes.count`).
  5. Re-decodes rejected candidates to confirm they really fail the rule.
  6. Checks the index, the build summary and the manifest totals.

Pre-download validation on scratch copies (`/tmp`) covered:

- the synthetic self-test
- the full 4091-row granule 2026-02-02 (one of the pinned backups),
  decoded by `iwv.py` and cross-checked byte-identical against an
  independent scratch decoder
- an end-to-end build+verify on that granule
- a one-bit corruption of the sample, caught by verify
- a forced-rejection run, in which build rejected the granule and verify
  re-decoded it and confirmed the rejection and the empty slot
- `validate` rejecting a truncated file and a wrong product name

## Novelty

- **No local or downstream 8-bit water-vapour family.** The only
  same-quantity family is `earthsearch_s2c1_l2a_wvp_water_vapour_u16`, which
  is 16-bit, from a different instrument (Sentinel-2 MSI / Sen2Cor) and a
  different encoding.
- **Other OLCI recipes:**
  - `mpc_sentinel3_olci_wfr_chl_oc4me_u8`: the marine product, a different
    file, log-chlorophyll codes.
  - `mpc_sentinel3_olci_lfr_lqsf_flag_word_u32`: the same OL_2_LFR
    collection, but a different member file (`lqsf.nc`), a packed flag word
    with no magnitude, and 32-bit.
- **Not a slice of the LQSF recipe.** `iwv.nc` is a separate product member
  and a separate download, and it holds a different physical quantity (an
  atmospheric column in kg/m²). This recipe ingests no file that LQSF
  ingests. Whether IWV counts as distinct enough from LQSF is a judgment
  call, which the judge may weigh.
- **Strict v2 risk.** IWV is a smooth, highly compressible field (zlib
  about 4.1× on the probe granule, 1.76–3.57× across the realized samples). It may sit close to other smooth u8
  geophysical rasters. No remapping was done to dodge the comparison.

## License

Copernicus Sentinel data legal notice (free, full and open; reproduction,
distribution and adaptation granted). Attribution: "Contains modified
Copernicus Sentinel data 2025-2026".
