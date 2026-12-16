# hf_wmu_ouster_os1_64_range_mm_u32

Per-scan raw range images from the roof-mounted **Ouster OS1-64** (Gen1, S/N
991951000513) on the WMU AD Assurance Lab's Kia Niro, `niro_2021` collection
(11 drives, Jan–Mar 2021, around Kalamazoo, Michigan), from the Hugging Face
dataset [`AD-Assurance-Lab/ouster-lidar-drives`](https://huggingface.co/datasets/AD-Assurance-Lab/ouster-lidar-drives)
pinned at revision `ffb426ec2b7bb88fcdaa3c9b5e16980ebaf246ad`.

One sample = one 360° scan = the native `range_mm` list (65,536 uint32 values,
millimetres, `0` = no return), written unchanged as little-endian uint32 in
source order: 1024 azimuth columns × 64 beams (legacy `ouster_ros` order).

| | |
|---|---|
| Series | `range_mm_u32` (primary, native_numeric, uint32 LE) |
| Samples | 2,350 scans (one 50-scan row group from each of 47 files, all 11 drives) |
| Primary bytes | 616,038,400 (262,144 B per scan) |
| Download | 216,511,363 B (47 footers + 47 column chunks + dataset card); full files are 13.9 GB |
| Licence | CC BY 4.0 (card front matter `license: cc-by-4.0`; Hub API gated=false, no extra terms) |

## Licence evidence

The pinned dataset card (9,661 B, SHA-256 `8209d09e…a795`) has `license: cc-by-4.0`
in its front matter and, under *Citation*, "CC BY 4.0. Please cite the paper for
the data you use", naming Brown et al., *Sensors* 22(16):5999, 2022
(doi:10.3390/s22165999) for `niro_2021`. The Hub API for the revision reports
`gated: false`, `private: false`, `cardData.license: cc-by-4.0`, and no
`extra_gated_*` fields. The publisher is the lab that recorded the data
(AD-Assurance-Lab, Western Michigan University). `download.sh` refetches the
card and checks its hash and licence line on every run.

## Scope and selection

* Only `niro_2021`: one sensor, one mount, one driver generation (column
  `range_mm`, azimuth-major order), 1024 × 10 Hz mode. Not included:
  `highway_2020` (sensor mounted the other way round, separate session) and
  the 2023–25 collections (newer driver, column `range`, beam-major order).
  Mixing in the 2023–25 data would put two pixel orders in one family.
* Each of the 47 lidar files (8 row groups of 50 scans; the last file of a
  drive has a short tail) gives one full row group: files sorted by path are
  numbered i = 0..46, and the kept row group is `i mod n_full_rgs`. The
  5-second windows therefore move along each drive. `2021-02-04_01` logged at
  about 3.3 Hz, so its windows span about 15 s. `2021-03-17_fev_16-08-45` is a
  truncated recording. The README notes both, and both are kept.
* Scans per drive: proportional to file count (`2021-02-04_01` gives 13 × 50,
  `2021-01-18_fev_13-06-04` gives 1 × 50).

## Width evidence

`range_mm` is parquet INT32 with converted type UINT_32, holding Ouster's
20-bit range field. In the probed chunk (`2021-01-16_00/scans_000`, row group
0), 1.09 % of values are above 65,535 and the maximum is 152,942 mm (about
150 m), so uint16 would truncate real returns. Because the field is 20 bits,
the top byte is always 0, which is an inherent property of the sensor format.
`build_summary.json` reports the collection-wide fraction above 65,535 and the
maximum. `verify.sh` fails if the maximum is below 100,000 mm or the fraction
is below 0.2 %. Realized over the whole pull (2,350 scans, 154,009,600 values):
0.735 % of values are above 65,535, every one of the 2,350 scans has at least
one such value, the median per-scan maximum is 152,402 mm, and the overall
maximum is 199,126 mm. That maximum is above the OS1-64 Gen1 rated range of
about 120 m, so it is probably a long-range or spurious return. It is kept
unchanged.

## Missing values and fill

`0` is the sensor's native no-return code and is kept. Over the whole pull
38.8 % of values are zero (per scan: min 0.116, median 0.405, max 0.825; the
probed chunk had 0.4986). The zeros are mostly on the upper, sky-facing beams:
beam-position zero fraction runs from about 0.95 on the top beam to 0 on the
ground beams. That is under the 80 % fill guard, but it is heavy. Parquet
nulls (null list, empty list or null element) are fatal everywhere, and none
occur.

## Pipeline

* `discover.sh` (metadata only) lists the tree at the revision, fetches 47
  64 KiB footer suffixes, and runs `scripts/discover_pins.py` to write
  `pins.tsv`: path, file size, LFS SHA-256, exact footer length and SHA-256,
  kept row group, and chunk offset/length/codec.
* `download.sh` fetches the card, then for each file the exact footer suffix
  (SHA-256 must match the pin) and the `range_mm` column chunk byte range.
  Each response must be HTTP 206 with the pinned `Content-Range` and length.
  Each chunk is fully decoded and semantically checked before it is kept, and
  its SHA-256 goes into `chunk_sha256.tsv`. Re-runs skip validated files.
* `build.sh` runs the parser self-test, re-checks the card, and decodes each
  chunk. It checks the recorded SHA-256, footer pins, 50 rows × exactly 65,536
  non-null values, values < 2^20, decoded min/max equal to the footer column
  statistics, and the degeneracy guards. It writes
  `samples/<id>/range_mm_u32/<drive>__scans_<NNN>__scan<SSS>.bin`,
  `index/<id>/samples.jsonl` and `index/<id>/build_summary.json`.
* `verify.sh` re-decodes every chunk and splits rows with an independent
  slot-by-slot level walker. It byte-compares every sample, recomputes every
  index field (min, max, zero count, count above 65,535, SHA-256), and rejects
  duplicate scans, stray files and degenerate scans. It also checks
  collection-level statistics and the manifest counts.

Parser: `scripts/owpq.py`, pure stdlib, derived from the accepted `minipq.py`
reader. It handles the thrift-compact footer and page headers, ZSTD
(`compression.zstd`, with the `zstd` CLI as fallback), SNAPPY, GZIP and
uncompressed codecs read per chunk, PLAIN dictionary pages, RLE_DICTIONARY
and PLAIN data pages, DATA_PAGE v1 and v2, the RLE/bit-packed hybrid, and
optional page CRC32. `scripts/selftest_owpq.py` exercises each of these
branches on synthetic chunks and checks the corruption, null and row-length
rejections.

Degeneracy guards (download, build and verify):

* per-scan zero fraction must be in [0.05, 0.95]
* scans must not be constant and must have at least 1,000 distinct non-zero
  values
* azimuth-major layout check: among value pairs that are both non-zero, the
  fraction within 3 % of each other at lag 64 (same beam, next azimuth step)
  must be at least 0.30 and at least 1.5 times the fraction at lag 1 (next
  beam, same column). On the first 16 chunks (800 scans) real scans have a
  ratio of at least 2.44 and lag-64 smoothness of at least 0.587; the same
  scans read beam-major have a ratio of at most 0.98 and are all rejected. This
  replaces an earlier beam-position zero-spread heuristic. Dense urban scenes
  in the 2021-01-18_fev windows took that heuristic down to 0.165, below its
  0.20 floor, while transposed scans reach 0.12, so it could not separate the
  two reliably.
* per-chunk zero fraction must be in [0.10, 0.90] (the first full run met a
  dense 2021-01-18_fev_13-00-08 window at 0.208, so the earlier [0.25, 0.75]
  bound was too tight)

## Novelty

`novelty.py --url` matched nothing from this source. At 32 bits, the
laser-range families are LAS Z/X int32 coordinates (swisstopo, USGS Geiger),
Aeva reflectivity f32, GOOSE xyz f32 and Hokuyo 2-D range f32. The only Ouster
family is CANOE OS1-128 *ambient NIR* uint16, a different width, quantity and
source. This recipe adds a native integer range image from a spinning
multi-beam automotive LiDAR, with the per-column beam-fan structure (ground
near, horizon far, sky zeros). The judgement against existing families rests
on the Strict v2 gate.

## Not emitted

`xyz` (float32, derived from range and beam angles), `intensity` (float32),
`reflectivity` and `noise` (uint16), timestamps, radar tracks, GNSS and IMU.
