# Prelinger MPEG-2 forward motion vectors, horizontal component (int16)

Each sample is one complete Prelinger Archives film. The payload is the
horizontal forward motion vector, in half-pel units, that the MPEG-2 encoder
chose for every coded frame-motion macroblock of the film's P and B pictures.
Values are reconstructed exactly as an ISO/IEC 13818-2 decoder does and
written in decode order as raw little-endian int16.

- Source: Internet Archive collection `prelinger`. The pinned items are the
  MPEG-2 program-stream originals uploaded in 2003-2005.
- License: every pinned item's `licenseurl` is
  `http://creativecommons.org/licenses/publicdomain/`. `discover.sh` checks it
  in `/metadata/<id>`, and `download.sh` checks it again per item in
  `/metadata/<id>/metadata/licenseurl`, aborting on any other value.
- Scope: 56 films are pinned and downloaded (3,606,313,773 bytes). 53 are
  built (1906-1970; screen ads, trailers, newsreel and instructional shorts,
  actuality footage): files of 18.9-146.8 MB, 41-318 s each, 7,128 s in
  total. 3 archived files are damaged and are excluded (see "Pinned source
  defects").
- Realized output: 53 samples, 72,094,532 int16 values, 144,189,064 bytes.
  Per sample: 348,081-3,389,807 values, median 933,865. Global range
  [-403, 403], 807 distinct values. 36.0 % exact zeros, 79.4 % with
  |v| <= 8, 53.7 % odd (half-pel) values. Per-sample top-value fill is at most
  58.4 %, with at least 517 distinct values per sample.
- Natural record: one film's whole MPEG-2 program stream, giving one sample.
  Films are not truncated or sharded.

## Selection (`discover.sh`, pinned in `sources.tsv`)

1. List `collection:prelinger AND format:"MPEG2"` with advancedsearch: 1874
   items on 2026-12-22.
2. Keep items with exactly the CC public-domain licenseurl (1845) and
   `item_size` <= 400 MB (325).
3. From `/metadata/<id>`, keep items with exactly one `format=MPEG2`,
   `source=original` file of 10-160 MB: 285 items, 15.3 GB.
4. Order by md5(identifier). Drop byte-identical duplicates. Range-GET 256 KiB
   of each file and require the pinned encoder profile on every complete
   picture of the head. Stop at 3.6 GB. Of the 237 files probed, 154 were
   dropped for another picture size (mostly 352x480, a different encoder with
   adaptive f_codes), 23 for 3.0 or 4.0 Mbit/s, and 4 that are not MPEG-2
   program streams. 56 were kept.

The pinned profile is one encoder configuration:

- MPEG-2 MP@ML, 368x480, frame_rate_code 4 (29.97 fps), 3,500,000 bit/s,
  interlaced, 4:2:0.
- Frame pictures only, in an IBBP GOP of 15 pictures.
- P f_codes (7,5,15,15) and B f_codes (7,5,7,5). The horizontal vector range
  is therefore always [-1024, 1023] half-pel.

The build re-checks this pin on every sequence header, sequence extension and
picture coding extension of every file, not only on the head.

## Decode (`scripts/mpeg2_mv.py`, pure standard library)

The program stream is demuxed to the video elementary stream (stream_id
0xE0). Every slice is then parsed completely at the macroblock layer:

- macroblock_address_increment (B.1) and its escape;
- macroblock_type (B.2-B.4), frame_motion_type, dct_type and
  quantiser_scale_code;
- motion vectors (motion_code B.10, motion_residual, field select, dmvector
  B.11);
- coded_block_pattern (B.9);
- every block: dct_dc_size and differential, then DCT coefficients from B.14
  or B.15 with escapes and end_of_block.

The coefficients carry no output, but they must be consumed exactly to stay
in sync.

Vectors are reconstructed per 7.6.3.1: delta from the code and residual,
plus the PMV prediction, wrapped into [-16f, 16f-1]. PMVs are updated per
7.6.3.2-7.6.3.3 and reset at slice start, on intra macroblocks, on P No-MC
macroblocks and on P skipped macroblocks (7.6.3.4).

Integrity checks. Any violation makes the build fail:

- after the last macroblock of a slice, only zero bits may remain before the
  next byte-aligned start code (bit-exact slice end);
- the slices of every picture must cover macroblocks 0..689 exactly once;
- every VLC must be valid;
- no block may have more than 64 coefficients;
- the program stream must never lose sync.

### Emission policy

A value is emitted for each P- or B-picture macroblock that is coded, has
`macroblock_motion_forward = 1`, and uses frame motion (frame_motion_type
'frame'). The following are not emitted:

- Skipped macroblocks: their vector is a decoder convention (P: zero, B:
  inherited from the previous macroblock).
- P No-MC macroblocks (implicit zero vector), intra macroblocks and
  concealment vectors.
- Field-motion macroblocks: two field vectors with a different vertical
  meaning. The build parsed 33.4 M field-motion vector sets (forward and
  backward counted separately) against 72.1 M emitted frame-motion forward
  vectors.
  Dual-prime macroblocks are not emitted either; none were seen. Both kinds
  are parsed and still update the predictors.
- Backward vectors and the vertical component. They are siblings of the same
  quantity and are left out so the recipe has a single series.

### Pinned source defects (`defective_sources.tsv`)

Three of the 56 archived files are damaged. Their stated MD5 matches
archive.org, so the damage is in the archived file and not in the download.
Each is listed with the exact error the primary decoder must raise, the exact
error the independent reader must raise, and external evidence:

- ChinaCli1935 and Petaluma1932: 16 bytes are missing inside one 2048-byte
  pack. A video PES packet declares more payload than the pack holds, and the
  next PES start code sits 16 bytes early, at 40,585,200 and 40,841,200
  respectively. ffmpeg 8.0.3 reports "ac-tex damaged" and "motion_type"
  errors at the same point.
- Threadin1950: in picture 1510 (a B picture), slice 22 ends cleanly after
  macroblock 504 and slice 23 starts at 506, so macroblock 505 is never
  coded. ffmpeg conceals it ("Warning MVs not available").

The build excludes a pinned file only if it fails with exactly the pinned
message. If it decodes or fails differently, the build stops. A format error
in any unpinned file still stops the whole build. Verify requires the
independent reader to fail on the same files with its own pinned message.

### Legacy picture-header fields

One B picture in KayStins1917 (picture 2759) carries forward_f_code 001 in
the MPEG-1 legacy picture-header field, where MPEG-2 says it "shall be" 111.
The field has no decoding meaning in MPEG-2, and decoders (ffmpeg included,
which reports no error on this file) ignore it. The picture coding extension
of that picture has the pinned f_codes, and every slice of the file parses
bit-exactly in both decoders. The primary decoder therefore counts such
fields (`legacy_vector_field_anomalies` in the index row and
build_stats.json: 1 in the whole build) instead of failing.

## Validation

- `scripts/selftest.py` runs in build and verify:
  - Exact Kraft sums of all VLC tables. B.14 is complete except the 12-zero
    start-code prefix. B.15 leaves unused exactly the code words of the
    entries it moves.
  - Random program streams written by an independent encoder model: I/P/B
    pictures, frame_pred_frame_dct 0 and 1, both intra VLC tables,
    concealment vectors, every macroblock type, skips, quantiser updates,
    frame, field and dual-prime motion, range-extreme vectors that force both
    wrap directions, escapes, the non-intra first-coefficient rule,
    intra_slice bits, several slices per row, and interleaved audio packets.
    Both the primary decoder and the independent reader must return the
    encoder's vector list exactly.
  - Truncation must be fatal, and most single-byte deletions must be fatal.
    A deletion inside coefficient data can resynchronise inside the block
    without changing any vector.
  - Mutation check during development: removing any of the PMV resets, the
    field DIV 2, either wrap bound or the first-coefficient rule makes the
    self-test fail.
- Real-data cross-check during development, against ffmpeg 8.0.3 on a
  4 MB head of TestTube1941:
  - The macroblock type and field/frame motion flag of all 185,610
    macroblocks in 270 pictures match `ffmpeg -debug mb_type`.
  - All 249 not-coded forward-predicted macroblocks are pixel-exact: the
    reference frame displaced by the reconstructed vector, with MPEG-2
    half-pel averaging, equals ffmpeg's decoded output.
- `verify.sh` re-derives every sample with `scripts/verify_reader.py`, a
  separately written string-based decoder. It has its own demux, VLC matching
  and PMV arrays, and shares only the Annex B code strings. The sample must
  match byte for byte, with the same exclusions, consistent index and
  manifest, values within [-1024, 1023], at least 64 distinct values and at
  least 1000 values per sample, top-value fill below 80 %, and no duplicate
  payloads.

## Usage

```bash
bash staging/ia_prelinger_mpeg2_forward_motion_vector_horizontal_i16/download.sh   # ~3.61 GB
bash staging/ia_prelinger_mpeg2_forward_motion_vector_horizontal_i16/build.sh      # BUILD_JOBS (default min(nproc,16))
bash staging/ia_prelinger_mpeg2_forward_motion_vector_horizontal_i16/verify.sh     # VERIFY_JOBS (default min(nproc,24))
```

Decode speed is about 2.2 MB/s per process for the primary decoder and about
2.3 times slower for the verify reader.

## Caveats

- Only items of 10-160 MB were eligible, to keep whole films within the
  download budget. The selection therefore leans towards shorts, ads and
  trailers rather than feature-length films.
- The series is an encoder decision, not a physical measurement. Vectors in
  low-texture or noisy areas reflect this encoder's search behaviour.
- About 10,100 vectors per second of film.
- 3 of the 56 downloaded files (317 MB) are damaged and produce no sample.
