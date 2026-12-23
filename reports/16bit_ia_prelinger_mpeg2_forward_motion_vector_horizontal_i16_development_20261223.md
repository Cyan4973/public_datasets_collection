# Prelinger MPEG-2 forward motion vector (horizontal) int16 development

## Outcome

Accepted `ia_prelinger_mpeg2_forward_motion_vector_horizontal_i16`. It is the corpus's first video-codec motion-vector family. Each sample holds the forward motion vector that one MPEG-2 encoder chose for each coded frame-motion macroblock of a Prelinger Archives film, horizontal component only. Vectors are reconstructed exactly as a conforming ISO/IEC 13818-2 decoder does.

How it differs from neighbouring families:
- The only other MPEG-2 recipe, `internetarchive_universal_newsreels_mpeg2_slice_quantiser_scale_u8`, emits per-slice quantiser scales from a different collection.
- The nearest family by Strict v2 is `ia_musopen_kickstarter_mp3_quantized_spectral_lines_i16`, at fdist 0.4939.
- Downstream has a dense optical-flow family (`flow_fw_left_f16`), so the novelty is labelled `new_quantity`, not `new_modality`.

## Source and rights

- Source: Internet Archive collection `prelinger`. These are the MPEG-2 program-stream originals uploaded 2003-2005, one `format=MPEG2`, `source=original` file per item.
- Selection: advancedsearch `collection:prelinger AND format:"MPEG2"` listed 1,874 items. Of these, 1,845 have the CC public-domain licenseurl and 285 have a single original of 10-160 MB. Items were taken in md5(identifier) order, with a 256 KiB head probe of the encoder profile; 56 of 237 probed items matched. Each pin has a size and an archive.org MD5 (`sources.tsv`).
- Downloaded: 56 files, 3,606,313,773 bytes.
- License: every pinned item's archive.org `licenseurl` is exactly `http://creativecommons.org/licenses/publicdomain/`. discover.sh checks it, and download.sh re-checks it per item and aborts on any other value.

## Shape and conversion

- Natural record: one complete film. No truncation, sharding or concatenation.
- Demux: program stream (packs and PES by length) down to the 0xE0 video elementary stream.
- Slice parse: every slice is decoded at the macroblock layer in pure-stdlib Python:
  - macroblock address increment, macroblock type, motion type, dct_type, quantiser;
  - motion_code, residuals and dmvector;
  - coded_block_pattern;
  - every DCT coefficient VLC and escape, consumed to stay in sync.
- Vector reconstruction (§7.6.3): PMV prediction, f_code wrap into [-1024, 1023], field DIV 2 / ×2, and resets at slice start, on intra, on P No-MC and on P skip.
- Emitted: the horizontal component of each coded P/B macroblock with `macroblock_motion_forward = 1` and frame motion, in decode order, as raw little-endian int16.
- Not emitted: skips, No-MC, intra, concealment vectors, field-motion vector sets (33.4 M, parsed only), dual-prime (none seen), backward vectors and the vertical component.
- Integrity: a slice that does not end bit-exact, a picture not covered exactly once, an invalid VLC, more than 64 coefficients in a block, or lost demux sync is fatal.
- Profile pin: enforced on every sequence header, sequence extension and picture coding extension. 368x480, frame_rate_code 4, 3,500,000 bit/s, MP@ML, interlaced 4:2:0, frame pictures, P f_codes (7,5,15,15), B f_codes (7,5,7,5).
- Damaged sources: 3 archived files are damaged, and their MD5s match archive.org. They are pinned in `defective_sources.tsv` and excluded only on their exact pinned error:
  - ChinaCli1935 and Petaluma1932 each lose 16 bytes inside a pack;
  - in Threadin1950, macroblock 505 of picture 1510 is never coded.
- Legacy header field: one MPEG-1 legacy picture-header f_code field, in KayStins1917, is counted rather than treated as fatal. It has no decoding meaning in MPEG-2.

## Accepted output

- Samples: 53 films (1906-1970, 24 distinct years, 7,128 s of video)
- Primary values: 72,094,532 int16
- Primary bytes: 144,189,064
- Sample size: minimum 348,081 values, median 933,865, maximum 3,389,807
- Range: [-403, 403] half-pel, all 807 values present
- Distribution: 36.0 % zeros, 79.4 % with |v| <= 8, 53.7 % odd (half-pel)
- Per sample: top-value fill at most 58.4 %, at least 517 distinct values
- Decode totals:
  - 213,630 pictures
  - 147,404,700 macroblocks
  - 6,408,900 slices
  - 3,183,926,709 DCT coefficients
  - 1 legacy header-field anomaly
- Aggregate SHA-256: `b7a3a8fa189363a239c04e6774542fc142d0cc7f08f2d5069beb5322b616c484`
- Strict v2: STRONG
  - best_bf 4.0994, top op `zl.sparse_num`, gap_pct 1.31
  - nearest fdist 0.4939
  - no corpus clones, no sibling clones, no fill warnings, no interleave warnings

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **verify.sh** (run by me, exit 0, 3:50):
  - The self-test passed.
  - The independent string-based `verify_reader.py` re-derived all 53 samples byte-identically.
  - It raised the pinned errors on the 3 defective files.
  - The manifest and index counts match.
- **Code review:**
  - The macroblock syntax order and the §7.6.3 PMV prediction, wrap and reset rules match the standard.
  - build.sh uses only local files.
  - No credentials anywhere.
- **Pixel-exact test against ffmpeg 8.0.3:**
  - Method: I used an instrumented scratch copy of the decoder and ffmpeg 8.0.3 rawvideo output, aligning anchors by picture-type sequence. Each forward-only not-coded P or B macroblock has no residual, so its decoded luma must equal the half-pel prediction from the reference anchor. That tests both vector components.
  - Result: 4,391 macroblocks across Oldsmobi1941, SanFranc1906_2 and MountTam1917 (3,063 with nonzero horizontal vectors) were all exact, with 0 mismatches.
- **Byte statistics:**
  - I sampled 9 films with `array('h')`: distributions are plausible, lag-1 correlation is 0.29-0.76 and zero-order entropy is 3.3-6.0 bits.
  - No value falls outside the encoder's ±403 search window, even though the representable range is ±1024. That is consistent with correct prediction and wrap.
- **Defect evidence:** I re-read the bytes around ChinaCli1935 and Petaluma1932 and confirmed the declared PES length overruns the next start code by 16 bytes, with pack alignment shifting by 16.
- **Rights:**
  - All 56 local licenseurl JSONs carry the CC public-domain URL.
  - A live /metadata probe of KayStins1917 confirmed it.
  - A live /files probe of Threadin1950 confirmed the pinned size and MD5.
- **Novelty:**
  - novelty.py found no motion-vector or Prelinger family locally or downstream.
  - The `--url` mode crashed with an 'Invalid IPv6 URL' error, a tooling bug, so I grepped the manifests, registry and ledger by hand instead.
  - Because downstream has `flow_fw_left_f16`, I labelled this `new_quantity`.
- **Near-duplicates:** the Oldsmobi1941, Operator1949 and MovieTra1950 namesake items are distinct titles per archive.org metadata, and no payloads are duplicated.
