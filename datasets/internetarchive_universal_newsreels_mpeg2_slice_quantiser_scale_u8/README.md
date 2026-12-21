# Universal Newsreels MPEG-2 per-slice quantiser_scale (uint8)

This recipe collects the MPEG-2 video encoder's rate-control quantiser step
size (**quantiser_scale**). There is one value per slice, which here is one
16-line macroblock row, so 30 values per 720x480 picture and about 899 values
per second of film. The values are read from the slice headers of 81 complete
Universal Newsreel MPEG-2 program-stream originals in the Internet Archive
`universal_newsreels` collection, with release years 1932-1967. Each sample
is one newsreel file, in decode (bitstream) order.

The level of quantiser_scale depends on the picture type (B pictures are
quantised more coarsely than I and P pictures), on scene complexity, and on
the slice position. Each slice position has its own pattern, and it repeats
from picture to picture.

## Source and selection

- Collection: https://archive.org/details/universal_newsreels. It holds 611
  items, and 603 of them have an `MPEG2` original. All originals were added
  by one uploader in a single batch, 2005-03 to 2005-06.
- `discover.sh` documents how `sources.tsv` was resolved on 2026-12-20:
  - from the advancedsearch listing and `/metadata/<id>` of every item, keep
    items with one `format='MPEG2'`, `source='original'` file of at most
    150,000,000 bytes, a public-domain `licenseurl`, and an identifier that
    starts with the release year. This leaves 460 eligible files (26.8 GB).
    The step drops the 16 items that have no licenseurl and 6 undated or
    compilation items, including the PAL `Suspense_Story_sync`.
  - group the files by release year, order each year by md5(identifier),
    and take the years round-robin.
  - range-GET the first 256 KiB of each file and require the pinned
    encoding profile (below). All 81 probed files passed.
  - stop at 4.4 GB.
- Result: 81 files from 31 release years (3 per year in the early years,
  2 per year from 1955), 4,398,051,652 bytes, 12.0-148.3 MB each (median
  44.1 MB).
- Realized build (2026-12-20): 81 samples, 0 fill exclusions, 295,096
  pictures (about 9,846 s of film), 8,852,880 values = 8,852,880 bytes.
  Samples hold 24,030-305,760 values (median 97,230). Values run 1..62
  with 16-35 distinct values per file. 5,374,290 slices came from linear
  (q_scale_type 0) pictures and 3,478,590 from non-linear ones. Per-file
  top-value fill is 6.9%-57.0% (median 17.9%).

### Encoding profile (homogeneity)

Every kept file must show all of the following:

- sequence header: 720x480, aspect_ratio_information 2 (4:3) and
  frame_rate_code 4 (29.97 fps);
- sequence extension: Main Profile @ Main Level, interlaced
  (progressive_sequence 0), 4:2:0, no size extensions;
- frame pictures only (picture_structure 3);
- exactly 30 slices per picture, with rows 1..30 each appearing once, in
  order.

A file that departs from this profile anywhere in the stream fails the
build. A 40-file survey across all years found the same profile everywhere,
apart from one PAL 720x576 compilation item, which is excluded by
identifier.

### Why quantiser_scale and not the raw quantiser_scale_code

The candidate card and screener planned to keep only files whose pictures
all signal `q_scale_type = 1`. Probing showed that this encoder switches
q_scale_type **picture by picture**. In the 40-file survey, every NTSC file
mixed both mappings: B pictures mostly use the linear mapping, and I/P
pictures mostly use the non-linear one. The mix also differs per file; for
example, the 1936 test file had 209 linear and 1,015 non-linear pictures. A
uniform-q_scale_type filter would therefore keep almost no files.

The same 5-bit code means a different step size under the two mappings, so
emitting raw codes would mix two scales. The recipe instead emits the value
a decoder computes, ISO/IEC 13818-2 7.4.2.2 Table 7-6:

- `q_scale_type = 0`: quantiser_scale = 2 x code (2, 4, ..., 62);
- `q_scale_type = 1`: quantiser_scale = 1-8, 10-24 step 2, 28-56 step 4,
  64-112 step 8.

This is the step-size multiplier used in inverse quantisation, so every
value in the series is in one physical unit. The manifest declares it as
`derived_operational_numeric` because of this normative table lookup.
Nothing else is remapped.

## License

The collection description says: "Universal City Studios gifted Universal
Newsreel to the American people, put the newsreels into the public domain,
and gave film materials to the National Archives in 1976." Every pinned
item has `licenseurl` http://creativecommons.org/licenses/publicdomain/.
`download.sh` re-checks the collection statement and each item's licenseurl.

## Decode

Pure-stdlib Python in `scripts/mpeg2_slices.py`:

1. Program-stream demux (ISO/IEC 13818-1). The parser walks MPEG-2 pack
   headers (14 bytes + stuffing), the system header and PES packets back
   to back. It keeps only the `0xE0` payloads, starting after
   9 + PES_header_data_length bytes. Audio (`0xC0`) and padding (`0xBE`)
   packets are skipped by their length. Any byte position that should
   hold a start code but does not is fatal. A raw byte scan of the whole
   file would pick up false "slice" start codes inside audio packets,
   which then show up as illegal 0 codes. Demuxing avoids that.
2. Video ES walk (ISO/IEC 13818-2). The parser reads the sequence header
   and sequence extension (profile check), the picture header (coding
   type), and the picture coding extension (picture_structure,
   q_scale_type). For slices `0x01..0x1E`, quantiser_scale_code is the top
   5 bits of the first payload byte. vertical_size is at most 2800, so
   there is no slice_vertical_position_extension, and MP@ML has no
   scalable or data-partitioning extensions.

`scripts/verify_reader.py` is a separate implementation. It walks the
packets with `struct` over a memoryview, accepts MPEG-2 PES headers only,
finds start codes with a regex, and uses the piecewise formula of Table 7-6.
`verify.sh` re-derives every sample with it and requires byte equality.

`scripts/selftest.py` builds synthetic program streams. They contain
stuffing, video PES split at random byte positions, audio packets with fake
slice start codes, padding, and streams with and without an end code. The
self-test requires both readers to reproduce the expected values exactly,
and checks that the naive byte scan does see false zero codes. It also
requires both readers to reject a code of 0, a 29-slice picture,
out-of-order rows, truncation, inserted garbage and a missing picture coding
extension.

## Output

- `samples/<id>/mpeg2_slice_quantiser_scale_u8/<identifier>.u8` holds raw
  uint8 values, one file per newsreel.
- `index/<id>/samples.jsonl` has one row per sample. Each row includes the
  source identifier and MD5, the release year, picture counts by type and
  by q_scale_type, min/max, top-value fill and sha256.
- `filtered/<id>/build_stats.json` holds the totals, the value histogram,
  slices per mapping, and any fill exclusions.

## Caveats

- Only slice-level quantiser_scale is captured. An encoder may change the
  quantiser per macroblock (macroblock_quant), and reading that would need
  full macroblock VLC decoding, which this recipe does not do.
- Fill rule: a file whose most frequent value covers 80% or more of its
  slices (a near-constant quantiser) is excluded and listed in
  `build_stats.json`. On the full build no file reached it; the highest
  fill was 57.0%.
- Value 62 (linear code 31, the largest step the linear mapping allows)
  appears 92,827 times, a small saturation pile-up at the top of the
  linear range. The non-linear table values 64-112 never occur.
- Extraction ratio: about 1 kept byte per 500 downloaded bytes
  (~8.9 MB from 4.4 GB). The field is spread over every slice of the video,
  so there is no leaner source. This ratio is worse than the accepted
  LibriVox MP3 global_gain recipe (about 1/209).
- The quantiser matrices loaded in the sequence header can differ between
  files. They scale the meaning of quantiser_scale per coefficient, but they
  are not emitted.
- Strict v2 (`zlsim.py gate`) on the full build gave verdict OK: not
  redundant, no sibling clones, no fill or interleave warnings. The
  candidate's own ratio is 4.19, its top op is `zl.divide_by_gcd`, and its
  production gap is -3.05%. Its nearest neighbours were
  `nasa_pds_viking2_seis_event_envelope_u8` (fdist 0.246, d_bf 0.23),
  `noaa_asos_1min_pg1_wind_speed_u8` (fdist 0.276, d_bf 0.067) and
  `hf_simulamet_jammertest25_gsv_cn0_u8` (fdist 0.356, d_bf 0.084), all
  above the 0.15 fdist threshold. The earlier head-prefix probe (60k
  values) said STRONG, with fdist 0.44; the full data sits closer to
  existing u8 families than that probe suggested.
- Archive.org may re-derive or replace files. If a pinned MD5 stops
  matching, download.sh fails loudly.
