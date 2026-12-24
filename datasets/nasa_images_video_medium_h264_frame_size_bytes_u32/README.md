# NASA Image and Video Library: ~medium.mp4 H.264 per-frame coded sizes (uint32)

One sample = one NASA video item (`nasa_id`) from the NASA Image and Video
Library (<https://images.nasa.gov/>). The sample holds the complete
`stsz` sample-size table of the H.264 video track of the item's uniform
`~medium.mp4` web rendition: one little-endian uint32 per coded frame
(access unit), in decode order. The values are x264 ABR rate-control
outputs. Periodic and scene-cut I-frames produce spikes (keyint 90), the
3-B-frame pyramid alternates P and B sizes, and scene complexity sets the
level. About 1-2 % of frames are larger than 65,535 bytes (the largest
frame is 892,552 bytes), so the upper bytes are really used.

Scope bound: this is not the whole library. After the rights filter
(NASA centres and HQ only, no third-party or copyright marks), only
`~medium.mp4` renditions of at most 400,000,000 bytes were pinned, and only
files of the single profile below with at least 1,000 frames at 1280x720 or
1280x674 are emitted: 4,631 of the 6,958 eligible renditions. Longer files,
mostly multi-hour live broadcasts, are out of scope.

## Regime (one encoder profile only)

The library's `~medium.mp4` renditions come from more than one pipeline.
This recipe keeps only the dominant FFmpeg/x264 profile and checks it per
file, in both `build.sh` and an independently written `verify.sh`:

- The `ftyp` is the FFmpeg mov-muxer default (`isom`, minor 0x200, `isomiso2avc1mp41`). The download checks this on the first 64 bytes, before fetching the moov. The AWS Elemental renditions (`M4V ` / `isomavc1mp42`) are skipped at that point and only their 64-byte head is kept as evidence.
- `moov/udta/meta/ilst/©too` is exactly `Lavf57.71.100`, and the moov contains no `Elemental` string. This excludes the newer AWS Elemental renditions, which are 1080x608 or 900x720 with 28k-200k frames.
- The x264 SEI user-data string in the first 4 KiB of `mdat` reports `x264 - core 148`, with `bframes=3`, `keyint=90`, `rc=abr` and `bitrate=2200`.
- There is exactly one `vide` trak with a single `avc1` sample entry, of width 1280.
- The height is 720 or 674. 1280x674 is a letterboxed output of the same profile (same encoder build, same options, same ABR target), so **it is included**. Any other height is excluded and counted.
- The mdhd timescale is divisible by 30 and every `stts` delta equals timescale/30, so the stream is exactly 30 fps.
- `stsz.sample_size == 0`, and the count equals the `stts` sum and is at least 1,000 frames.
- Integrity: the stsz sums over all traks (video and AAC audio) equal the mdat payload size (mdat size minus its 8- or 16-byte header, so 64-bit largesize is handled), and every `stco`/`co64` chunk offset lies inside the mdat payload. The top-level box sizes add up to the pinned Content-Length.

Only the video track is emitted. The AAC audio `stsz` is used only for
the integrity sum. When stsz tables are byte-identical (re-uploads of the
same encode under different ids), only the first, by `seq`, is emitted. The
filter is never loosened to mix encoder regimes. The rejection counts per
reason are written to `filtered/<id>/build_stats.json`.

## Realized output (build 2026-12-24)

| Step | Count |
| --- | --- |
| Pinned files (`sources.tsv`) | 5,521 |
| Skipped at download: ftyp is not the Lavf one (Elemental etc.) | 600 |
| Skipped at download: moov after mdat | 0 |
| moov fetched | 4,921 (1,618,838,246 range bytes) |
| Rejected: under 1,000 frames | 231 |
| Rejected: width not 1280 | 23 |
| Rejected: height not 720/674 | 15 |
| Rejected: x264 options | 1 |
| Rejected: duplicate stsz table | 20 |
| Rejected: encoder tag, Elemental string, frame rate, stsz sum or chunk offsets | 0 |
| **Emitted samples** | **4,631** (4,582 at 720, 49 at 674) |

- Every Lavf-ftyp file whose moov was fetched carries the `Lavf57.71.100` tag. All of them also pass the 30 fps, stsz-sum and chunk-offset checks.
- Values: 43,505,657 uint32, 174,022,628 bytes, minimum 34, maximum 892,552.
- Frames per video: median 5,555, range 1,000 to 91,619.
- 1.29 % of values (560,474) are larger than 65,535.
- Samples per centre: JSC 1,640, GSFC 975, KSC 895, HQ 616, GRC 151, MSFC 118, ARC 65, SSC 59, AFRC 57, LRC/LaRC 39/16.

## Rights

The license is a US Government work, public domain in the US, under the NASA
Images and Media Usage Guidelines
(<https://www.nasa.gov/nasa-brand-center/images-and-media/>). Third-party
material is marked as such, so `scripts/discover.py` keeps only items that
meet all of these conditions:

- The API `center` is one of JSC, KSC, GSFC, MSFC, AFRC, LaRC or LRC (the API uses both codes for Langley), ARC, GRC, SSC or HQ. JPL items are excluded because JPL is operated by Caltech. MAF and WSTF items are also excluded.
- No title, description, keyword, album, location, photographer or secondary creator contains `©`, `copyright`, `(c)`, `all rights reserved` or `courtesy`. This rule is conservative: it also drops items that only say "music courtesy of ...".
- No photographer or secondary creator names a third party, such as a commercial launch provider, a foreign agency, a university or a broadcaster.

## Source resolution (`scripts/discover.py`, author time)

- Enumerate every video in `images-api.nasa.gov/search?media_type=video`, sharded by year. Deep, unsharded paging returned duplicates (8,903 hits gave 8,624 unique ids), and so did a 942-hit year shard. So years with more than 100 hits are split by centre, every shard is re-paged until the number of unique ids equals `total_hits`, and the shards must add up to the global `total_hits`.
- Apply the rights policy above.
- HEAD `https://images-assets.nasa.gov/video/<nasa_id>/<nasa_id>~medium.mp4`. S3 answers 403 when the rendition is missing. For every 200, pin Content-Length, ETag, `x-amz-version-id` and Last-Modified in `sources_all.tsv`.
- Bound the scope with `discover.py select`, which writes `sources.tsv`: keep files whose `~medium.mp4` Content-Length is at most 400,000,000 bytes, about 22 minutes at the profile's 2.4 Mbit/s.

Resolved on 2026-12-24 (full counts in `discovery_summary.json`):

| Step | Count |
| --- | --- |
| Unique video items (equals `total_hits`) | 8,903 |
| Excluded by centre: JPL / MAF / WSTF | 303 / 127 / 3 |
| Excluded by credit mark | 43 |
| Excluded by third-party credit | 249 |
| Eligible after the rights policy | 8,178 |
| `~medium.mp4` present (HEAD 200) / absent (403) | 6,958 / 1,220 |
| Pinned files in `sources_all.tsv` (1.96 TB) | 6,958 |
| Selected (at most 400 MB) | 5,521 (496 GB of files) |

Why the bound: the moov is consistently about 0.37 % of the file, and a
probe of 56 files showed 0.37-0.43 %. All 6,958 files would need about
7.2 GB of moov ranges, over the 5 GB download cap. They would also give
about 780 MB of output, dominated by 106 multi-hour live-broadcast
recordings (2-5 GB files, up to 520k frames each). The bound keeps edited
features, clips, b-roll and briefings, and drops the 1,437 longest
recordings, which are mostly live event broadcasts.

The third-party regex is applied to credit fields only, not to titles, and
it errs towards exclusion. For example, it also drops a few NASA "Marshall
Television" credits because they match "televisi".

## Download (`download.sh` -> `scripts/fetch_ranges.py`)

Every request is a curl byte-range GET, with 6 concurrent workers and
retries. For each pinned file the script fetches:

1. bytes 0-63, which hold `ftyp` and the next box header;
2. 32-byte header probes to walk the remaining top-level boxes (64-bit largesize and size 0 are handled);
3. the whole `moov`, whose size comes from its box header, and, in the same request when `mdat` follows closely, at most 4096 bytes of the `mdat` payload.

The rest of the `mdat` payload is never fetched. Files are skipped and
listed in `skipped.tsv` in two cases:

- the ftyp is not the Lavf ftyp; the file keeps only its 64-byte head (`<seq>.head`);
- the `moov` comes after `mdat`; the file is not downloaded in full.

Expected transfer: about 0.0037 x 496 GB, roughly 1.6-1.9 GB of moov ranges
(less after the Elemental skips), plus about 4 KB per file.
Every response must be a 206 whose ETag and Content-Range total match
`sources.tsv`. Any drift or HTTP error is fatal: the script lists every
failure, then exits 1. A finished item is marked by `items/<seq>.json`, so
re-runs skip completed items.

## Build and verify

- `build.sh` (`scripts/build.py`, using `scripts/nasa_mp4.py`) applies the filter and writes the following outputs:
  - `samples/<id>/h264_video_frame_size_bytes_u32/<seq>.bin`;
  - `index/<id>/samples.jsonl`, which adds `nasa_id`, centre, date, width, height, ETag, min/max (taken from the stored uint32 values), the count above 65,535 and a SHA-256 to the standard fields;
  - `filtered/<id>/decisions.tsv` and `build_stats.json`.
- `verify.sh` (`scripts/verify.py`) does not import the build parser. It re-parses every moov with its own box-tree parser and reapplies the filter. It re-checks every `skipped.tsv` reason from the stored head (ftyp skips must have no moov on disk). It then checks that exactly the expected set of items was emitted, byte for byte, along with the index fields and min/max. It also checks that no sample is degenerate (at least 50 distinct values), that the upper 16 bits are used, the repository floors, the 1 GB cap and the manifest totals.

The box walker and both parsers were self-tested on synthetic MP4 files.
The cases covered a co64 table with a 64-bit largesize mdat, stco with a
32-bit mdat, the 674-pixel letterbox height, and negative cases: wrong
encoder tag, height, width, frame rate, x264 options or stsz sum, and too
few frames. The cases also include a rejected `M4V ` ftyp. A live end-to-end run on 10
pinned files fetched, built and verified cleanly. Six Lavf files passed,
with the stsz sum exactly equal to the mdat payload. Four Elemental files
from 2026 uploads were skipped on their ftyp.
