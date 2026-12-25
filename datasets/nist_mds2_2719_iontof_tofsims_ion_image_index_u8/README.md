# NIST mds2-2719 ToF-SIMS per-m/z secondary-ion image indices (uint8)

Source: NIST Public Data Repository record
[mds2-2719](https://data.nist.gov/od/id/mds2-2719), v1.0.0,
DOI [10.18434/mds2-2719](https://doi.org/10.18434/mds2-2719). The data comes from
Forbes, Gillen, Souna and Lawrence (2022), *Pharmaceutical polymorph identification
and multicomponent particle mapping with non-negative matrix factorization*.
License: NIST open license (17 U.S.C. 105). The RMM record gives
`license = https://www.nist.gov/open/license`, and `download.sh` re-checks that.

## What is collected

The record has a single 5.73 GB ZIP64 archive. Most of it is the proprietary raw
IONTOF `.itm`/`.ita` files. The scans' per-m/z chemical images sit in five sample
folders. IONTOF SurfaceLab exported each image as one 8-bit PackBits palette TIFF:

| folder | scan | raster | channels | m/z range (u) |
|---|---|---|---|---|
| Acetaminophen_Particles | acetaminophen powder impacted on NuSil | 512 x 512 | 266 | 1.01-461.11 |
| IJP_Acetaminophen_Array_1 | inkjet-printed 10x10 array ("Sample 4") | 768 x 768 | 115 | 15.02-345.23 |
| IJP_Acetaminophen_Array_2 | inkjet-printed array ("Sample 7") | 768 x 768 | 237 | 1.01-346.20 |
| IJP_Acetaminophen_Array_3 | inkjet-printed array, D2O-exposed ("Sample 5") | 768 x 768 | 356 | 0.83-348.21 |
| Migraine_Medicine_Particles | commercial migraine medicine particles | 256 x 256 | 306 | 1.01-371.24 |

Each sample is one channel image, emitted unchanged: its stored 8-bit palette
indices, row-major, top row first. The palette is not applied. The export
convention is `index = floor(count * 255 / M + 0.5)`, where `M` is the image's
maximum count. The values are therefore **display-normalised export indices, not
raw ion counts**. They sit on a sparse per-image lattice: 0/85/170/255 when M = 3,
steps of 12.75 when M = 20, and so on. Each index row records the smallest
consistent `M` (`inferred_peak_count`), along with the distinct levels, zero
fraction and mode share.

There are three raster sizes but only one export convention and one instrument.
The raster size depends only on the scan, so the sizes are not separate regimes.

Excluded:
- the three `(0) - 0.0.tif` total-ion images, which sum over all masses (248 levels,
  a different quantity);
- the three top-level `Mask ...` copies of array channels;
- every non-TIFF member.

Degenerate rule, fixed before the full download and applied to every folder alike:
- drop a channel with fewer than 3 distinct values, or with one value on more than
  95 % of its pixels;
- drop a byte-identical duplicate of an earlier kept channel.

The dropped list goes to `filtered/<id>/build_stats.json`.

During authoring, about 430 of the 1,280 images were decoded: all of Migraine and
the first 4 MB of every other run. Zero fraction varies a lot by folder. The median
is about 0.74 for Migraine and about 0.84 for the particle scan, but only 0.2-0.6
for the arrays. Expect a Strict v2 fill warning: the gate's mode share takes the
maximum over 6 sampled files, and sparse particle channels are the natural state
of this data.

## Realized output (build 2026-12-25)

Totals:
- 1,253 samples and 505,610,240 bytes, from 1,280 channels considered.
- Raster sizes: 266 at 512², 708 at 768², 279 at 256².

Drops:
- 27 images were dropped, all from Migraine, and all because the modal value
  covered more than 95 % of pixels. Nothing was dropped in the other four folders.
- No byte-identical duplicates were found.

Image statistics across the kept samples:
- Aggregate zero fraction is 0.506.
- Median mode share is 0.62, and 322 samples have a mode share of 0.8 or more.
- Distinct levels range from 3 to 30, with a median of 9.
- The inferred `M` ranges from 2 to 29 and peaks at 4-8. A cluster of 85 images
  have `M` = 20. No image is saturated.

Strict v2 (`tools/autocollect/strict_v2.py gate`):
- Verdict STRONG, with no redundant series and no sibling clones.
- One fill warning: the sampled-max mode share is 0.936.
- The nearest neighbour is the PIV synthetic particle images u8, at fdist 0.43 and
  d_bf 1.28.
- The other near neighbours are QuickDraw bitmaps (0.49) and digitised boomer
  sonar (0.50).
- MIBI-TOF is not among the nearest neighbours.
- The best OpenZL op is `zl.divide_by_gcd`, with best ratio 13.8. This is expected
  from the per-image max-normalised lattice: indices are multiples of 255/M after
  rounding, and exact multiples when M divides 255.

## Acquisition

`download.sh` never fetches the whole archive. It works in four steps:
1. It range-GETs the tail and parses the ZIP64 EOCD against pins.
2. It range-GETs the exact central directory: 205,575 B, sha256 pinned,
   1,361 entries.
3. It derives the five contiguous byte runs that hold the 1,280 channel members
   (166,547,777 B) and requires them to equal the pinned runs.
4. It fetches each run in resumable 8 MiB chunks. Every chunk must be HTTP 206 with
   the exact `Content-Range`.

Each completed run is validated member by member:
- the local header matches the central directory;
- inflate succeeds and CRC-32 and size match;
- the TIFF tag set is the expected one: 8-bit, PackBits, palette, 1 row per strip,
  and the raster side expected for the folder;
- every strip decodes to exactly one row.

Expected download: about 166.9 MB.

## Scripts

- `download.sh`: the acquisition steps above (curl only).
- `build.sh`: runs `scripts/selftest.py` first, on synthetic PackBits/TIFF/ZIP
  inputs including 0x80 no-op headers and the rejection of runs that cross the row
  boundary. Then `scripts/tofsims.py build` writes
  `samples/<id>/tofsims_ion_image_index_u8/<folder>_p<peak>_mz<m/z>.u8` and
  `index/<id>/samples.jsonl`.
- `verify.sh`: `scripts/verify.py` shares no code with the build. It re-parses the
  central directory, re-inflates and re-decodes all 1,280 members with its own
  TIFF/PackBits code and applies the same rules. It then compares every sample
  byte-for-byte and every index field, and checks floors, the cap and the manifest
  scope.

## Caveats

- The values are normalised per image, so the same index means a different count
  in different images. This is the upstream export convention and is kept as stored.
- The nearest local families are MIBI-TOF raw ion counts u8
  (`bia_sbiad873_combplex_mibitof_raw_ion_counts_u8`: metal-tagged tissue, unit-step
  counts) and other sparse count maps. Here the ions are molecular secondary ions
  from organic crystals, and the lattice is max-normalised.
