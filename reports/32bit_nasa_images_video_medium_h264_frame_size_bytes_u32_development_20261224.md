# NASA Image and Video Library H.264 frame-size uint32 development

## Outcome

Accepted `nasa_images_video_medium_h264_frame_size_bytes_u32`. It contains the per-frame coded sizes in bytes of the H.264 video track of NASA's uniform `~medium.mp4` web renditions. The values come from the ISO-BMFF `stsz` sample-size table, in decode order, with one sample per NASA video item.

This is the first coded-frame-size (bitstream rate-control) family at any width, both locally and in the downstream mirror. The nearest codec-side families measure different quantities: `ia_prelinger_mpeg2_forward_motion_vector_horizontal_i16` (motion vectors) and `ia_musopen_kickstarter_mp3_quantized_spectral_lines_i16` (spectral lines).

## Source and rights

- Source: NASA Image and Video Library. Items are enumerated through `images-api.nasa.gov/search?media_type=video`, sharded by year and centre until unique ids equal the 8,903 `total_hits`. Assets come from `images-assets.nasa.gov/video/<nasa_id>/<nasa_id>~medium.mp4`.
- Pinning: `sources.tsv` pins Content-Length, S3 ETag, `x-amz-version-id` and Last-Modified for 5,521 files of at most 400,000,000 bytes, selected from 6,958 eligible renditions.
- Download: anonymous byte-range GETs fetch only the moov box plus at most 4 KiB of the mdat head. ETag and Content-Range are checked on every response.
- Fetched bytes on disk: 1,622,998,907.
- License: United States Government work (public domain in the U.S.), under the NASA Images and Media Usage Guidelines (https://www.nasa.gov/nasa-brand-center/images-and-media/). NASA video is "generally not subject to copyright in the United States", and third-party material is marked with the holder's name.
- Rights filter: only NASA civil-servant centres and HQ are kept. JPL (303 items), MAF (127) and WSTF (3) are excluded. 43 items with copyright, (c) or courtesy marks and 249 items with third-party credits are also dropped.

## Shape and conversion

The natural record is one NASA video item. Each sample is the complete `moov/trak[vide]/mdia/minf/stbl/stsz` entry_size table, written as little-endian uint32 (a byte swap of the native big-endian u32). The AAC audio stsz is used only for an integrity sum.

Filters, applied in build and independently in verify:

- FFmpeg isom ftyp;
- `©too` tag equal to `Lavf57.71.100`;
- an x264 SEI reporting core 148 with bframes=3, keyint=90, rc=abr and bitrate=2200;
- a single avc1 vide trak, 1280 wide, 720 or 674 high (674 is the letterboxed variant of the same profile);
- exactly 30 fps from stts;
- at least 1,000 frames;
- the stsz sum over all traks equals the mdat payload, and every chunk offset lies inside mdat.

Byte-identical stsz re-uploads are emitted once.

Rejections:

| Reason | Count |
| --- | --- |
| Non-Lavf ftyp (Elemental), skipped at download | 600 |
| Fewer than 1,000 frames | 231 |
| Width not 1280 | 23 |
| Height not 720 or 674 | 15 |
| x264 options | 1 |
| Duplicate stsz | 20 |

## Accepted output

- Samples: 4,631 (4,582 at 1280x720, 49 at 1280x674)
- Values: 43,505,657 uint32
- Bytes: 174,022,628
- Frames per sample: minimum 1,000, median 5,555, maximum 91,619
- Value range: 34 to 892,552 bytes
- Values above 65,535: 560,474 (1.29%)
- Samples per centre: JSC 1,640, GSFC 975, KSC 895, HQ 616, GRC 151, MSFC 118, ARC 65, SSC 59, AFRC 57, LRC/LaRC 39/16
- Strict v2: OK. The nearest family is `boem_ogora_completion_monthly_gas_volume_u32` (fdist 0.365, d_bf 0.121). best_bf is 2.118 with top op `zl.range_pack`, gap_pct is -1.14, and mode share is 1.08%.

Scope bound: about 1,437 longer renditions, mostly multi-hour live broadcasts, are excluded. Including them would need more than 7.2 GB of moov ranges, over the per-candidate download cap.

## Judge checks

- `gate.py` passed with no warnings. I ran `verify.sh` myself and it succeeded: 4,631 samples verified byte for byte by an independent parser, with index min/max and manifest totals matching.
- **Option strings:** I extracted the full x264 option string from all 4,631 emitted mdat heads. There is exactly one, apart from `threads` (22 at height 720, 21 at 674), so the homogeneity claim is confirmed.
- **Independent parse:** for seqs 01288, 04378 and 02046 I parsed the moov with naive `struct` scanning. The stsz following `hdlr vide` equals the emitted `.bin` exactly. The audio trak comes first in these files, so the right track is emitted.
- **Value distributions:** across 10 samples the mean bitrate is about 2.06-2.30 Mbit/s, matching the ABR 2,200 target. I-frame spikes recur every 90 frames or fewer, and P/B alternation has period 4. The lag-4 interleave advisory is this GOP rhythm of one scalar quantity, not interleaved components.
- **Weak material:** only 9 samples (0.6% of values) are mostly static podcast screens, such as seq 02046 with 153 distinct values. A shingle scan found only 4 near-duplicate revision pairs. Neither justifies a repair.
- **Rights:** I opened the NASA guidelines page myself. The scripts contain no credentials (anonymous curl range GETs only), and no personal data is emitted.
- **Novelty:** `novelty.py --terms` and `--type/--instrument/--archive` show no comparable family locally, in the registry, in the ledger or downstream. No images.nasa.gov host appears in any recipe or registry row. The downstream `le-u32` mirror has no video or codec family. `novelty.py --url` crashes with the known IPv6 parsing bug.
