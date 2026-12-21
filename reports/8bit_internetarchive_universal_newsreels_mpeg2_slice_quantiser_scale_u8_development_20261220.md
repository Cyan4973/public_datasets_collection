# Universal Newsreels MPEG-2 per-slice quantiser_scale uint8 development

## Outcome

Accepted `internetarchive_universal_newsreels_mpeg2_slice_quantiser_scale_u8`. It holds the MPEG-2 video encoder's per-slice rate-control quantiser step size (quantiser_scale). Values come from the slice headers of 81 complete Universal Newsreel MPEG-2 program-stream originals in the Internet Archive `universal_newsreels` collection. Each sample is one newsreel file, in decode order.

This is the first video-codec quantiser stream in the corpus. Its closest conceptual relative is `internetarchive_librivox_mp3_granule_global_gain_u8`, an audio-codec quantizer gain. It is labelled `new_quantity`: codec quantizer side-information already exists as a modality, but a video encoder slice quantiser does not.

## Source and rights

- Collection: https://archive.org/details/universal_newsreels. It has 611 items, 603 with an MPEG2 original, all uploaded in one batch in 2005.
- Selection, done by discover.sh and pinned in sources.tsv:
  - Keep items with a single `format='MPEG2'`, `source='original'` file of at most 150 MB, a public-domain licenseurl, and an identifier that starts with the release year. 460 files (26.8 GB) qualify.
  - Take release years round-robin, ordered by md5(identifier) within each year.
  - Probe the first 256 KiB of each file for the encoding profile.
  - Stop at 4.4 GB.
- Pinned download: 81 files, 4,398,051,652 bytes (12.0–148.3 MB each), with per-file size and MD5 from archive.org `/metadata`.
- License: public domain.
  - The collection description says: "Universal City Studios gifted Universal Newsreel to the American people, put the newsreels into the public domain, and gave film materials to the National Archives in 1976."
  - Every pinned item's licenseurl is `http://creativecommons.org/licenses/publicdomain/`.
  - download.sh re-checks both and aborts otherwise. The 16 items without a licenseurl were not selected.

## Shape and conversion

- **Demux.** A pure-stdlib MPEG-2 program-stream demuxer walks the pack headers and PES packets by their lengths. It keeps only the stream 0xE0 payloads, which start 9 + PES_header_data_length bytes into each packet. Audio, padding and the system header are skipped, and lost sync is fatal.
- **Profile check.** The video elementary-stream walk enforces, on every picture: 720x480, aspect code 2, frame_rate_code 4, MP@ML interlaced 4:2:0, frame pictures only, and slice rows 1..30 exactly once each, in order.
- **Value per slice.** Each slice gives one value. The parser reads the 5-bit quantiser_scale_code and decodes it with the current picture's q_scale_type (ISO/IEC 13818-2 Table 7-6):
  - linear mapping: quantiser_scale = 2 × code;
  - non-linear mapping: the normative table.
- **Why the decoded value.** The encoder switches q_scale_type picture by picture according to the step range it needs, so the decoded quantiser_scale is the only single-unit representation. The series is declared `derived_operational_numeric`.
- **Fatal conditions.** Code 0, a wrong slice count, truncation and any profile violation stop the build. Nothing is dropped or imputed.
- **Exclusion rule.** A file whose most frequent value fills 80% or more would be excluded. None was.
- **Not captured.** Macroblock-level quantiser changes and per-file quantiser matrices; the README documents both.

## Accepted output

- Samples: 81 (31 release years, 0 fill exclusions)
- Primary values: 8,852,880 uint8 (8,852,880 bytes)
- Pictures: 295,096, about 9,846 s of film. By type: I 19,760, P 98,329, B 177,007.
- Slices by mapping: 5,374,290 linear, 3,478,590 non-linear
- Sample size: minimum 24,030, median 97,230, maximum 305,760 values
- Value range: 1..62, with 16–35 distinct values per file
- Per-file top-value fill: 6.9%–57.0% (median 17.9%)
- Aggregate decoded SHA-256: `bc0d2a19d84fbe7d5838e2367d4bc68e45fbcc40af8d23bebc5c00bdc11ccc48`
- Extraction ratio: about 1 kept byte per 497 downloaded. The field is spread through every slice, so no leaner source exists.
- Strict v2: OK.
  - Own result: best_bf 4.189, top op zl.divide_by_gcd, production gap -3.05%.
  - Nearest family: `nasa_pds_viking2_seis_event_envelope_u8` (fdist 0.2463, d_bf 0.226, c_top3 0.169).
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate.** `gate.py` passed with no warnings.
- **Verify.** I ran `verify.sh` and it exited 0. The self-test passed, and the independent `verify_reader.py` re-derived all 81 samples byte-equal to the built ones, with matching index and manifest totals.
- **Third decode.** I wrote my own demux and slice parser in /tmp. It reproduces `1932-02-04_Pacific_Armada.u8` exactly (97,230 values).
- **Decoder bits.** I checked the picture coding extension bit positions against the spec:
  - q_scale_type is byte 3, bit 4;
  - picture_structure is the low 2 bits of byte 2.
- **Mapping choice.** Per-picture statistics show I and P pictures in the non-linear mapping with values 2–7. B pictures are split between linear (8–62) and non-linear (2–20). So the encoder picks the mapping by step range, which supports decoding to quantiser_scale.
- **Histogram.** It lies only on the Table 7-6 lattice. The mode is 4, the curve decays smoothly, and value 62 holds a saturation pile at the top of the linear range. All 81 sample hashes are unique.
- **Rights.** I quoted the public-domain statement from the collection metadata on disk. All 81 licenseurl files read CC publicdomain. No script carries credentials, and build and verify make no network calls.
- **Novelty.**
  - `novelty.py --terms` matches only LibriVox global_gain and the JPEG DCT coefficients, with no downstream matches.
  - `--type`, `--instrument` and `--archive` each return 0 matches.
  - `novelty.py --url` crashes on an existing recipe URL (Invalid IPv6). That is a tool bug, so I grepped manifests for archive.org instead; none use universal_newsreels.
