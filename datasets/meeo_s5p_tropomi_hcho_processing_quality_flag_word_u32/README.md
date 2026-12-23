# Sentinel-5P TROPOMI L2 HCHO processing quality flag word (uint32)

Each sample is one complete orbit swath of the per-pixel
`PRODUCT/SUPPORT_DATA/DETAILED_RESULTS/processing_quality_flags` word from a
Copernicus Sentinel-5P TROPOMI Level-2 formaldehyde granule (`L2__HCHO__`,
DLR processor 02.04.01). Values are the native uint32 words, stored row-major as
`[scanline][ground_pixel]` with 4172 or 4173 scanlines x 450 pixels (about 1.88 M words, 7.5 MB).
There are 48 samples, one per calendar month from 2019-08 to 2023-07, for a total of
90,123,750 values and 360,495,000 bytes.

## Source and license

- Bucket: AWS Open Data `meeo-s5p` (eu-central-1, managed by MEEO), with anonymous,
  unsigned, virtual-host HTTPS requests (`https://meeo-s5p.s3.amazonaws.com/<key>`).
- License: the Copernicus Sentinel Data legal notice. The AWS registry entry
  `sentinel5p.yaml` says `License: https://sentinel.esa.int/documents/247904/690755/Sentinel_Data_Legal_Notice`
  and lists the `meeo-s5p/OFFL/` and `meeo-s5p/RPRO/` ARNs. The notice grants free,
  full and open access, including reproduction, distribution and adaptation.
  `download.sh` fetches both and checks them. Attribution: "Contains modified
  Copernicus Sentinel data 2019-2023".

## Scope and selection (scripts/s5p_pqf.py, `selected_slots`)

- **Processor 02.04.01 only.** The selection matches the filename field exactly and also checks
  the root attribute `processor_version`. In the 2026-12 bucket survey,
  02.04.01 HCHO was RPRO 2018-05..2022-07 (mixed with 01.01.05 until 2018-11)
  and OFFL 2022-08..2023-07. OFFL from 2023-08 on is 02.05.00 or later, and earlier
  OFFL is 01.01.0x, 02.01.0x, 02.02.01 or 02.03.00. All of these are excluded, because flag definitions
  can change between versions.
- **5.5 x 3.5 km era only.** Before 2019-08-06, TROPOMI used 7 km along-track
  sampling, giving about 3245 scanlines per orbit, which is a different spatial regime. Every slot is
  on or after 2019-08-15.
- Slot i (0..47) uses month i of 2019-08..2023-07, listing day 15. The stream is RPRO up to
  2022-07 and OFFL after that. Candidates are sorted by sensing start, and the slot takes the first one at position
  `(5*i + j) mod n` that passes the structural checks and the content rule, which spreads
  orbit start times over the day. At discovery, six candidates were skipped for
  off-nominal scanline counts (3735, 3736, 4174). The result is 29 orbits with 4172 rows and
  19 with 4173.
- Products other than HCHO (NO2, O3, CLOUD, ...) also have quality words, but they are deliberately left out.

## Byte-range acquisition

Each granule is about 750 MB, but the flag variable is only about 0.35 MB stored, so whole files are
never fetched.
`discover.sh` was run once by the author on 2026-12-23. It lists day 15 of each month, then walks the HDF5 metadata
of each chosen granule through a curl page cache (16 KiB pages, `If-Match`
on the listed ETag). It reads both the name index and the link creation-order index,
because verify uses the latter. It then reads the 4 stored chunks. Every touched page run and chunk extent
is pinned in `scripts/ranges.tsv`: key, object size, ETag, kind, offset, length
and SHA-256. That is 576 ranges and 26,911,689 bytes. The table's SHA-256 and byte total are pinned
in `scripts/s5p_pqf.py`.
`download.sh` fetches exactly those ranges with `curl -r`, using a per-transfer `If-Match`
on the pinned ETag so that a re-uploaded object fails with 412. Each range is validated for length and SHA-256,
and missing or bad ranges are re-fetched over up to 6 passes. Finally, every granule is re-parsed from its
local ranges alone (`check-downloads`). The expected download is about 27.0 MB.

## Decode

`scripts/h5lite.py` is the repository's pure-stdlib HDF5 reader, copied unchanged.
`s5p_pqf.py` presents each granule as a sparse view of its pinned ranges, and any
read outside them is an error. It routes h5lite's `struct.unpack_from` through a
small shim. The parse goes root -> PRODUCT -> SUPPORT_DATA -> DETAILED_RESULTS
-> processing_quality_flags, and checks:

- datatype: uint32 LE
- filters: shuffle(4) + deflate(9), no fletcher32
- layout: chunked (1, ceil(rows/2), 225), 4 chunks, filter mask 0, full key coverage
- shape: (1, 4172|4173, 450)
- `_FillValue`: 4294967295
- the flag table (113 meanings/values/masks), which must be identical in every granule

Each chunk is then zlib-inflated and unshuffled (byte plane k becomes byte k of each word). The chunks are assembled,
dropping the padded row of 4173-row orbits, and written unchanged in little-endian order.
The length-1 time axis is squeezed. Fill words (0xFFFFFFFF) are kept in place and
counted. None occurred in the 48 pinned orbits.

Content rule (the same in discover, build and verify):

- at least 20 distinct words
- modal share at most 0.70
- fill share at most 0.10
- at least 5% of non-fill words have bits 16..31 set
- every non-fill low byte is a declared code
- bit 31 is never set

At discovery the orbits had 142-234 distinct words and modal shares of 0.13-0.23.

## Verification

`verify.sh` (`scripts/verify_pqf.py`) decodes along an independent path:

- it writes each granule's ranges into a sparse temporary file of the full object size
  and parses it through `mmap` with the real `struct` module
- it resolves groups via the creation-order index
- it inflates in streaming mode
- it checks every written row in the forward-shuffle direction: `row[k::4]` must equal
  the slice of inflated plane k

It also recomputes the statistics with `array('I')`, re-applies the content rule, and checks
every index field, the sample file set and the manifest totals. `build.sh` first
runs `scripts/selftest_s5p_pqf.py`, a synthetic test of the shuffle reversal, chunk assembly
with padded edges, sparse reads and the shim, the content-rule boundaries, the strict
filename filter and the slot rule.

## Files

- `discover.sh`: author-time resolution of `scripts/ranges.tsv`; not needed by download
- `download.sh`, `build.sh`, `verify.sh`: the script contract, with logs under `$DATA_DIR/logs/<id>/`
- `scripts/s5p_pqf.py`: selection, discovery, plan, check-downloads, build
- `scripts/verify_pqf.py`: independent verifier
- `scripts/selftest_s5p_pqf.py`: synthetic self-test
- `scripts/h5lite.py`: HDF5 reader
- `scripts/ranges.tsv`: pinned ranges
