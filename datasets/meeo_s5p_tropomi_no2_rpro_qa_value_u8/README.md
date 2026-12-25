# Sentinel-5P TROPOMI L2 NO2 RPRO qa_value (uint8)

Each sample is one complete orbit swath of the per-pixel `PRODUCT/qa_value`
from a Copernicus Sentinel-5P TROPOMI Level-2 nitrogen dioxide granule
(`L2__NO2___`, RPRO reprocessing, KNMI processor 02.04.00). Values are the
native uint8 codes (0 = no data .. 100 = full quality, scale_factor 0.01,
_FillValue 255), stored row-major as `[scanline][ground_pixel]`:

- 3245 or 3246 scanlines x 450 pixels (about 1.46 M codes) before 2019-08-06, at 7 x 3.5 km
- 4172 or 4173 scanlines x 450 pixels (about 1.88 M codes) after that date, at 5.5 x 3.5 km

There are 129 samples, one orbit every 12 days from 2018-05-01 to 2022-07-15.
The realized row counts are 24 orbits with 3245 rows, 15 with 3246, 54 with 4172 and 36 with 4173.
The total is 225,938,700 values, which is also the byte count.

## What qa_value is

The KNMI NO2 retrieval sets `qa_value` as a product of multiplicative penalty
factors:

- cloud radiance fraction
- snow/ice
- surface albedo
- solar zenith angle
- air-mass factor
- processing error and warning flags

The file comment reads 'A continuous quality descriptor, varying between 0 (no
data) and 1 (full quality data). Recommend to ignore data with qa_value < 0.5'.
Because the value is a product of a few discrete factors, the codes sit on a
lattice of about 30-40 levels. In the probes, the most common were 100 (30%),
74 (20-28%), 0 (15-16%), 73, 88, 69, 93, 22, 7, 10, 30 and 33. The orbit swath has strong
spatial run and blob structure: HDF5 shuffle+deflate stores it at about 0.6-0.7 bits
per value, while the order-0 entropy is about 2.8 bits.

## Source and license

- Bucket: AWS Open Data `meeo-s5p` (eu-central-1, managed by MEEO), accessed with anonymous,
  unsigned, virtual-host HTTPS requests (`https://meeo-s5p.s3.amazonaws.com/<key>`).
- License: the Copernicus Sentinel Data legal notice. The AWS registry entry
  `sentinel5p.yaml` says `License: https://sentinel.esa.int/documents/247904/690755/Sentinel_Data_Legal_Notice`
  and lists the `meeo-s5p/OFFL/` and `meeo-s5p/RPRO/` ARNs. The notice grants free,
  full and open access, including reproduction, distribution and adaptation.
  `download.sh` fetches both and checks them. Attribution: "Contains modified
  Copernicus Sentinel data 2018-2022".
- This is the same bucket and license as the accepted
  `meeo_s5p_tropomi_hcho_processing_quality_flag_word_u32`. That recipe reads a
  different product (`L2__HCHO__`) and a different variable (a uint32 enumerated
  error code plus a warning bitfield, not a scalar quality score).

## Scope and selection (scripts/s5p_qa.py)

- **RPRO processor 02.04.00 only.** The filename processor field must be exactly `020400`,
  the stream must be `RPRO`, and the root attribute `processor_version` must be
  `2.4.0`. The bucket's RPRO 2018 day folders also hold the older 01.02.02
  files, RPRO 2024+ folders hold 02.06.00, and OFFL 2022-07-26+ is 02.04.00 to 02.09.01, with
  qa definitions that change from 02.05. All of these are excluded. RPRO 020400 starts
  on 2018-05-01. 2018-04-30 has only 010202 files.
- **Slots.** Slot k (0..128) is listing day 2018-05-01 + 12*k, so the last slot is
  2022-07-15. The record ends on 2022-07-25.
- **Keys come from the listing.** Each day prefix is listed. Keys are never guessed, because
  production timestamps vary.
- **Complete orbits.** Each chosen orbit must be complete, which the scanline-count check enforces,
  because partial orbits have off-nominal row counts such as 2905. Days with fewer
  listed orbits than the usual 14-15 are logged but allowed. For example, 2019-04-02 lists 10.
- **Fixed orbit slot.** Candidates are the day's 020400 orbits whose sensing starts on that day. They are
  ordered by the distance of the sensing start from 10:00 UTC, which gives a daylight swath over
  Africa, Europe and the Indian Ocean. The first one that passes is pinned. A candidate is skipped, and the
  next-closest orbit taken, only for an off-nominal scanline count or a failed content
  rule. Any other structural surprise is fatal.
- **Era.** 2019-08-06, the day of the along-track switch, is not a slot day. Rows must be
  {3245, 3246} before the switch and {4172, 4173} after it, and the root title must say
  `7.0x3.5km` or `5.5x3.5km` to match. Both eras carry the same quantity and pixel
  semantics. The era and row count are recorded per sample.
- **One product.** The qa_value of other S5P products (HCHO, CO, O3, CLOUD, ...) is deliberately not
  included.

## Byte-range acquisition

Each granule is 0.45-0.62 GB, but `qa_value` is a single stored chunk of about 130-160 KB, so whole files are never fetched.

`discover.sh` was run once by the author on 2026-12-24. It lists the 129 day prefixes and walks the
HDF5 metadata of each chosen granule through a curl page cache (16 KiB pages,
`If-Match` on the listed ETag). It reads both the name index and the link
creation-order index, because verify uses the latter. It then reads the single
stored chunk.

Every touched page run and the chunk extent are pinned in `scripts/ranges.tsv`, with these columns:

- key
- object size
- ETag (S3 multipart, not an MD5)
- kind
- offset
- length
- SHA-256

The table's SHA-256 and byte total are pinned in `scripts/s5p_qa.py`.

`download.sh` fetches exactly those ranges with `curl -r`, using a per-transfer
`If-Match` on the pinned ETag so that a re-uploaded object fails with 412. Each range is validated for
length and SHA-256, and missing or bad ranges are re-fetched over up to 6 passes. Finally, every
granule is re-parsed from its local ranges alone (`check-downloads`).

The pinned table has 645 ranges: 516 metadata page runs and 129 chunks. That is 34,181,608 bytes, about
265 KB per granule, so the expected download is about 34.3 MB including the license files.
At discovery, 27 candidates were skipped, all for off-nominal scanline counts:

- partial orbits of 685-3660 rows
- 3735/3736-row orbits
- 4174-row orbits

No candidate failed the content rule. 110 slots took the orbit closest to 10:00 UTC, 14 took the
second-closest, 4 the third and 1 the sixth. 2019-04-02 lists only 10 orbits, but its
chosen orbit is complete.

## Decode

The HDF5 reader (`h5lite.py`) and the sparse range reader (`SparseSource` plus the
`struct` shim) are **imported, not copied**, from
`datasets/meeo_s5p_tropomi_hcho_processing_quality_flag_word_u32/scripts/`.
The scripts fail at once if that directory is missing.

The parse goes root -> PRODUCT -> qa_value and checks:

- root `processor_version` `2.4.0`, `id` equal to the granule id, and the era title
- qa_value attributes: `long_name` 'data quality value', `_FillValue` 255, `valid_min` 0,
  `valid_max` 100, `scale_factor` 0.01, `add_offset` 0, `units` '1'
- datatype: unsigned 8-bit
- filters: exactly shuffle(1) + deflate(3) + fletcher32
- layout: chunked, chunk dims (1, rows, 450), exactly 1 chunk at offset 0, filter mask 0

The last 4 bytes of the chunk are the HDF5 Fletcher-32 checksum, stored
little-endian. It is computed over big-endian 16-bit words with one's-complement folding, and it is checked against
the rest of the chunk. That remainder is zlib-inflated and must be exactly rows*450 bytes.
Shuffle with 1-byte elements is the identity. The codes are written unchanged. The length-1
time axis is squeezed. Codes 0 and 255 are kept in place and counted per sample (`zero_count`,
`fill_count` in `samples.jsonl`).

Content rule (the same in discover, build and verify):

- every code is in 0..100 or is 255
- at least 15 distinct codes
- modal share < 0.80
- fill share <= 0.10
- share of codes 1..100 >= 0.20

At discovery the orbits had these statistics:

- 28-40 distinct codes
- modal code 100 or 74, with a modal share of 0.23-0.42
- zero share of 0.154-0.163
- no fill codes (255)

## Verification

`verify.sh` (`scripts/verify_qa.py`) decodes along an independent path:

- it writes each granule's ranges into a sparse temporary file of the full object size
  and parses it through `mmap` with the real `struct` module
- it resolves groups via the creation-order link index
- it checks Fletcher-32 with a plain modular formulation (residues mod 65535)
- it inflates in streaming mode and byte-compares the result with the sample

It also recomputes the statistics with `bytes.count`, re-applies the content rule, and checks every index
field, the sample file set and the manifest totals. `build.sh` first runs
`scripts/selftest_s5p_qa.py`, a synthetic test that covers:

- Fletcher-32 against a modular reference, on odd lengths and blocks of more than 360 words
- the unfilter path, including corrupted chunk bodies and trailers and wrong sizes
- sparse reads and the shim
- the content-rule boundaries
- the strict key filter (010202, 020600, OFFL and other products are rejected)
- the slot and candidate-order rule

## Files

- `discover.sh`: author-time resolution of `scripts/ranges.tsv`; not needed by download
- `download.sh`, `build.sh`, `verify.sh`: the script contract, with logs under `$DATA_DIR/logs/<id>/`
- `scripts/s5p_qa.py`: selection, discovery, plan, check-downloads, build
- `scripts/verify_qa.py`: independent verifier
- `scripts/selftest_s5p_qa.py`: synthetic self-test
- `scripts/ranges.tsv`: pinned ranges
