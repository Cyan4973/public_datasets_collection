# ncei_km0414_em120_d_datagram_beam_reflectivity_i8

Native signed 8-bit per-beam seabed reflectivity from the old-format
Kongsberg/Simrad EM120 12 kHz depth datagram `'D'` (0x44). The data are
decoded from the raw vendor files of R/V Kilo Moana cruise KM0414 (Honolulu to
Honolulu, 2004-06-20 to 2004-07-10, a deep-water survey around Hawaii) in the
NOAA NCEI multibeam archive.

There is one primary series, `em120_d_reflectivity_i8`: byte 14 of each 16-byte
`'D'` beam entry, the beam-averaged backscatter strength in 0.5 dB codes. One
sample is one raw survey-line file (about one hour, about 250 pings x 120-191
valid beams, so about 45k values). Pings are in stored order, and beams are in
stored order inside each ping. Depth, distances, angles, range, quality factor,
detection window and beam number are not emitted, not even as auxiliaries.

## Source and rights

- Raw files: `https://data.ngdc.noaa.gov/platforms/ocean/ships/kilo_moana/KM0414/multibeam/data/version1/MB/`.
  This is an anonymous Apache listing with 437 `em120-<doy>-<hhmmss>-<seq>.mb56.gz`
  files (1.757 GB) and 12 `em1002-*` files, which are not used. No checksums
  are published.
- MB-System `.inf` companions: `s3://noaa-dcdb-bathymetry-pds/mb/ships/kilo_moana/KM0414/multibeam/data/version1/MB/generated/`
  (anonymous HTTPS, not requester-pays).
- License basis: the NCEI ISO collection record
  `gov.noaa.ngdc.mgg.multibeam:KM0414_Multibeam` (fetched 2026-12-25) lists
  only these constraints: not for navigation, a "raw/preliminary, use with
  caution" caveat, distribution and use liability disclaimers, and a "Cite as"
  request (R2R 2004). It states no reuse restriction. The NODD terms for the
  DCDB bucket say the data "are open to the public and can be used as desired"
  (attribution requested, no implied endorsement). This is the same basis as
  the accepted TN188 EM300 and Healy EM122 recipes. The quotes are in
  `manifest.toml [license]`.

## Selection

1. All 437 em120 files are pinned by exact byte count (HTTP HEAD,
   2026-12-25). Their `.inf` files are pinned by size and MD5 (S3 ETag), along
   with the parsed record and good-beam totals (`scripts/pins.tsv`).
2. Selected: files whose `.inf` reports at least 50 records (435 files,
   1,756,663,368 bytes). Two files are excluded.
   `em120-181-225432-0087` has 2 pings. `em120-181-230101-0088` has 12 pings,
   logged across a sonar restart in seven modes, with 11 % of its beams at
   -128. The next smallest file has 58 pings. `download.sh` and `build.sh`
   re-derive the rule from the downloaded `.inf` files.
3. Every valid-checksum, well-formed `'D'` ping is kept, whatever its mode.
   The zres, xyres and range sample-rate bytes change between pings, but the
   0.5 dB reflectivity unit does not depend on them. Shallow-water modes occur
   only in the first and last files near Honolulu.
4. Exact duplicates are dropped. These are `'D'` datagrams with the same
   (date, time, ping counter) as one already seen and identical bytes. Probing
   found one, a logger re-write next to a corrupt 1.6 KB span in
   `em120-175-040817-0056`. Same-key datagrams with different bytes would be
   kept and counted. Counts are in `filtered/<id>/ingest_stats.json` and the
   index.
5. Empty pings (Nv = 0) contribute nothing. A file needs at least 10
   non-empty pings to become a sample.

Realized scope (build 2026-12-25): 435 samples, 111,032 kept pings and
19,856,397 int8 values (bytes). Two exact re-logged `'D'` datagrams were
dropped, one each in `em120-175-040817-0056` and `em120-181-050737-0069`. No
same-key collisions occurred, 5 pings were empty, and no file was skipped.
-128 never occurs. 0 occurs 15,943 times (0.08 %).

For 4 files (`em120-175-010817-0053`, `em120-187-215938-0232`,
`em120-188-095939-0244`, `em120-188-175940-0252`), the build keeps 1-2 more
valid-checksum `'D'` pings than the MB-System `.inf` record count (+1/+2/+1/+1
pings, +165/+337/+167/+174 beams). Every one of these files has a truncated
tail or a resync span in which a partner datagram (`'F'`/`'S'`) of that ping
is missing. MB-System appears to drop a ping whose datagram set is incomplete.
This recipe keeps the vendor `'D'` datagram, because its checksum and
structure are valid. This is within the declared max(2, 1 %) tolerance.
Overall, Σ kept beams is 503 more than Σ `.inf` good beams (19,855,894),
after subtracting the 2 dropped duplicates.

## Probe evidence (2026-12-25, 11 whole files spread over the cruise)

- All datagrams are model 120 and big-endian, and every `'D'` has length =
  32 + 16*Nv with strictly increasing beam numbers. Per file, the `'D'` count
  and Σ Nv equal the MB-System `.inf` record and good-beam totals exactly.
- Reflectivity in the 9 probe files that pass the selection rule: 658,658
  values, 134 distinct, range -98..+38. The most common value is -64 at 2.6 %;
  per file the top value is at 2.7-4.9 %. There are no -128 values, and 0
  occurs 372 times (0.06 %), since 0 is a legitimate 0 dB value near the
  specular peak. Pings show the across-swath angular response with a nadir
  specular peak, e.g. `-79 -77 -73 -70 -67 ... -48 -7 -44 -55 ... -78 -80`.
- 'e' datagrams often carry bad checksums. They are counted and ignored,
  as in TN188.
- Early Strict v2 gate (`strict_v2.py gate` on those 9 probe samples): verdict
  **OK**. The nearest family is `tr_ood:alphaearth_embedding_axis_i8` at
  fdist 0.144, but d_bf is 0.354 and c_top3 0.085, so it is not a clone. The
  RSTN SRS band A families, which the KM0405 `'S'` seabed-image snippets
  cloned, are at fdist 0.226/0.228 with d_bf 0.115/0.120. The probe found
  best_bf 2.247 (delta_int) and a production gap of -0.04 %.

## Decode

Pure standard-library Python (`scripts/km0414_em120.py`), adapted from the
accepted TN188 EM300 walker:

- gzip stream decode, never written to disk. The byte order is detected from
  the first datagram.
- Datagram walk: u32 length, STX, type, model, body, ETX, u16 byte-sum
  checksum. A `'D'` ping is used only with a valid checksum. Framing breaks
  are resynchronised to the next checksum-valid datagram (at most 64 spans
  and max(1 %, 64 KiB) per file), and every span is reported. A framed
  datagram with another model is fatal if its checksum is valid, so an EM1002
  stream cannot slip in. Otherwise it is skipped as garbage.
- `'D'` layout: header `'>HIIHHHHHBBBBH'` after STX+type, then Nv 16-byte
  beams at byte 32 of the datagram counting the length field (28 after STX):
  `'>HhhhHHBBbB'`, with reflectivity the signed `b` at beam byte 14.
- Output: the reflectivity bytes of all kept beams, concatenated.

`scripts/verify_em120.py` re-decodes independently with zlib and
`struct.iter_unpack`, without importing the build module. It re-applies the
duplicate rule and compares every sample byte for byte, plus the index fields,
the per-file `'D'`/kept/duplicate/mode counts and the manifest totals. It
rejects degenerate samples and series.

## Running

```bash
bash staging/ncei_km0414_em120_d_datagram_beam_reflectivity_i8/download.sh   # ~1.757 GB + 1.4 MB .inf
bash staging/ncei_km0414_em120_d_datagram_beam_reflectivity_i8/build.sh
bash staging/ncei_km0414_em120_d_datagram_beam_reflectivity_i8/verify.sh
```

All scripts honour `DATA_DIR` (default `.data`) and log to
`$DATA_DIR/logs/ncei_km0414_em120_d_datagram_beam_reflectivity_i8/`.

## Novelty and caveats

- No accepted 8-bit family holds per-beam multibeam reflectivity. The nearest
  8-bit multibeam families are the EM122 XYZ88 quality factor u8, the EM122
  XYZ88 incidence-angle adjustment i8 and the EM302 water-column amplitude i8.
  The only `multibeam_seabed_backscatter` family is the 16-bit EM2040
  seabed-image `noaa_dcdb_rainier_em2040_seabed_image_i16`. The rejected
  `ncei_km0405_em120_seabed_image_amplitude_i8` used the `'S'` within-beam
  snippet time series of a different cruise. This recipe uses the
  beam-averaged `'D'` value, one per beam. It is new content in a known
  modality (multibeam sonar), not a new modality.
- The extraction ratio is poor: about 20 MB kept from 1.76 GB of gzip,
  because `'S'`, `'P'`, `'A'` and `'C'` datagrams dominate the files. No
  leaner native source exists: the S3 `.fbt` files are MB-System re-encodings
  without the vendor codes. The absolute kept volume (about 20 MB) is modest
  but well above the floors.
- TN188 (`ncei_tn188_em300_d_datagram_depth_soundings_u16`) reads the same
  datagram type from a different ship, sonar, cruise and field. Its
  reflectivity byte is not emitted there.
