# ncei_tn188_em300_d_datagram_depth_soundings_u16

Native 16-bit per-beam multibeam soundings from the old-format Kongsberg/Simrad
EM300 depth datagram `'D'` (0x44), decoded from the raw vendor files of
R/V Thomas G. Thompson cruise TN188 (East Pacific, 2005-11-28 to 2006-01-09)
in the NOAA NCEI multibeam archive.

Three primary series, each holding one homogeneous scalar field of the same
beam entries (never interleaved):

| series | field | type | unit lattice |
| --- | --- | --- | --- |
| `em300_d_depth_z_u16` | depth below transmit transducer `z` | uint16 | 4 cm (zres byte = 4) |
| `em300_d_acrosstrack_y_i16` | across-track distance `y` | int16 | 16 cm (xyres byte = 16) |
| `em300_d_range_u16` | beam range `range` (two-way travel time code) | uint16 | 0.5/1128 s ≈ 0.443 ms two-way per code (half the inverse range sampling rate) |

One sample per raw survey-line file (about 30 minutes of logging, typically
~290 pings x 108-135 valid beams, ~37k values per series), beams in
transmitted order, ping after ping. Along-track distance, beam angles, quality
factor, detection window and reflectivity are not emitted.

## Source and rights

- Raw files: `https://data.ngdc.noaa.gov/platforms/ocean/ships/thomas_g._thompson/TN188/multibeam/data/version1/MB/`
  (anonymous Apache listing; 1,068 numbered `NNNN_YYYYMMDD_HHMMSS_raw.mb56.gz`
  files plus one odd `..._raw_b` file that is not used; 3.89 GB; no published
  checksums).
- MB-System `.inf` companions: `s3://noaa-dcdb-bathymetry-pds/mb/ships/thomas_g._thompson/TN188/multibeam/data/version1/MB/generated/`
  (anonymous HTTPS, not requester-pays).
- License basis: the NCEI ISO collection record
  `gov.noaa.ngdc.mgg.multibeam:TN188_Multibeam` lists only liability and
  not-for-navigation disclaimers, a "raw/preliminary, use with caution"
  caveat, and a "Cite as" request. It states no reuse restriction. The NODD terms for the DCDB
  bucket say the data "are open to the public and can be used as desired"
  (attribution requested, no implied endorsement). This is the same basis
  as the accepted Healy EM122 and Rainier EM2040/EM304 recipes. See
  `manifest.toml [license]` for the quotes and citation.
- Metadata quirk: the ISO record's citation says "from 28-Nov-05 to
  29-Nov-05", but the TN188 directory holds files from 2005-11-28 to
  2006-01-09 in several logging sessions (line numbers restart per session).
  The next cruise, TN189, starts on 2006-01-21, so the files don't overlap.

## Selection

1. All 1,068 numbered files are pinned by exact byte count (HTTP HEAD,
   2026-12-20), and their `.inf` files by size and MD5 (`scripts/pins.tsv`).
2. Selected: files whose `.inf` reports `Maximum Depth >= 1000 m` (1,025
   files, 3,566,778,144 bytes). Excluded: 39 shallow-water files (logged in
   the zres 1/2 cm, 4510/1504 Hz modes) and 4 files without any depth.
   `download.sh` re-derives this rule from the downloaded `.inf` files.
3. Per ping, the build keeps only `'D'` pings whose own header reads
   `(model 300, serial 99, zres 4, xyres 16, srate 1128)`. Probes showed the
   resolution bytes change from ping to ping inside a file: xyres switches
   between 16 and 8 cm, and srate between 1128 and 1504 Hz in some lines. The
   Nov 28-29 transit and a few Dec 27 / Jan 9 lines are at zres 8. Pings in
   other modes are dropped and counted per file and mode in
   `filtered/<id>/ingest_stats.json`. All three series use the same kept pings.
4. A file becomes a sample only if it has at least 10 kept pings.

Realized (build 2026-12-20): of the 1,025 selected files, 909 emit a sample
(per series). 116 are skipped with fewer than 10 target-mode pings, mostly the
Nov 28-29 zres-8 transit lines. The selected files hold 288,485 valid-checksum
`'D'` pings: 224,783 are kept, and 63,702 in other modes are dropped and counted.
The largest dropped modes are zres 8 / xyres 16 / 1128 Hz (28,675), xyres 8 /
1128 Hz (10,528), xyres 8 / 1504 Hz (8,183) and zres 1 / 4510 Hz (4,685).
Each series has 29,400,035 values (58,800,070 bytes), with a median of about
36k values per sample, for 176,400,210 primary bytes in total. Every emitted
file matches its `.inf` record and good-beam counts exactly, with zero framing
resync events. Distinct stored values: depth 48,222, across-track 41,360,
range 10,006.

## Decode

Pure standard-library Python (`scripts/tn188_em300.py`):

- gzip stream decode (never written to disk). The byte order is detected from
  the first datagram (big-endian throughout TN188).
- Datagram walk: u32 length, STX 0x02, type, model (always 300), body,
  ETX 0x03, u16 byte-sum checksum. A `'D'` ping is used only with a valid
  checksum. The `'e'` datagrams of this logger have checksums off by one;
  those failures are counted and ignored, since `'e'` is not decoded. Framing
  breaks are resynchronised (bounded) and every span is reported. A truncated
  trailing datagram is skipped and reported.
- `'D'` layout: header `'>HIIHHHHHBBBBH'` (26 bytes after STX+type: model,
  date, time ms, ping counter, serial, heading, sound speed, transducer depth,
  max beams, Nv, zres, xyres, sample rate), then Nv 16-byte beams at datagram
  byte 32 (`'>HhhhHHBBbB'`: z, y, x, depression, azimuth, range, quality,
  window, reflectivity, beam number), then a 1-byte transducer-depth offset
  multiplier, ETX and checksum (length = 32 + 16*Nv). On the full test file
  `0230_20051211_130947`, the parsed `'D'` count (289) and Σ Nv (37,370)
  equal the MB-System `.inf` record and good-beam totals exactly.
- Output: z, y and range of every beam of every kept ping, byte-swapped to
  little-endian. Index min/max come from the stored 16-bit values.

`scripts/verify_em300.py` re-decodes independently with zlib and
`struct.iter_unpack`, without importing the build module. It compares every
sample byte for byte, plus the index fields, per-file mode/kept/dropped counts
and manifest totals, and rejects degenerate samples and series.

## Running

```bash
bash staging/ncei_tn188_em300_d_datagram_depth_soundings_u16/download.sh   # ~3.57 GB + 3.3 MB .inf
bash staging/ncei_tn188_em300_d_datagram_depth_soundings_u16/build.sh
bash staging/ncei_tn188_em300_d_datagram_depth_soundings_u16/verify.sh
```

All scripts honour `DATA_DIR` (default `.data`) and log to
`$DATA_DIR/logs/ncei_tn188_em300_d_datagram_depth_soundings_u16/`.

## Novelty and caveats

- Nearest local families: `noaa_dcdb_rainier_em304_kmall_mrz_soundings_f32`
  (same quantity class, but float32 `#MRZ` from a 2023 EM304),
  `ncei_healy_hly1901_em122_xyz88_beam_quality_factor_u8` (a different cruise,
  datagram and quantity) and `noaa_dcdb_rainier_em2040_seabed_image_i16`
  (backscatter snippets). No 16-bit family holds multibeam soundings stored as
  native scaled integers. This is new content in a known modality, not a new
  modality.
- Extraction ratio is poor (~2 % of the gzip bytes per series). No leaner
  native source exists: the S3 `.fbt` files are MB-System re-encodings, not
  the vendor codes.
- Depth codes are noisy at the 4 cm lattice. If the Strict v2 gate flags depth
  as a clone, the across-track ramp and the U-shaped range series remain the
  distinctive primaries.
