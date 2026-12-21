# Spoken English Wikipedia: Vorbis floor1 Y[0] codes (uint8)

Native 7-bit Vorbis I **floor1 Y[0]** codes, one per audio packet (MDCT
block), read from 130 complete Spoken English Wikipedia recordings on
Wikimedia Commons. Y[0] is the first amplitude post of the spectral-envelope
(floor) curve of channel 0, at frequency position X = 0. The encoder quantizes
it on the floor1 lattice 0..127 (multiplier 2, so one step is about 1.1 dB).
Short (256-sample) and long (2048-sample) blocks are interleaved in coded
order, about 40-350 packets per second of read speech. The value **255** is a
structural sentinel: it marks packets whose channel-0 floor is flagged unused
(nonzero bit 0, a block coded as digital silence). In those packets Y[0] is
not present in the bitstream.

## Source and selection

- Source: the files of
  [Category:Spoken English Wikipedia](https://commons.wikimedia.org/wiki/Category:Spoken_English_Wikipedia).
  Each file is one volunteer reading of one article, or one part of an
  article. Originals come from `upload.wikimedia.org`, not transcodes.
- `discover.sh` documents how `sources.tsv` was resolved on 2026-12-20:
  1. Commons API listing of the category: 2,719 files, 2,641 of them
     `application/ogg`.
  2. Pre-filter on API facts:
     - license allowlist: CC BY-SA 2.5/3.0/4.0, CC BY 3.0/4.0, CC0, Public
       domain. Dropped: 46 GFDL, 1 GFDL 1.2, 1 CC BY 1.0, 1 CC BY 2.0 uk and
       1 CC BY-SA 1.0;
     - MediaWiki Ogg metadata showing a single Vorbis stream, 1 channel,
       44100 Hz, vendor `Xiph.Org libVorbis I *`.
     Dropped here: 822 stereo files, 210 files at other sample rates, the
     aoTuV, Lancer, Lavf-muxed and pre-1.0 "Xiphophorus" encodes, Opus,
     FLAC, WAV and MP3. This leaves 1,505 candidates.
  3. Range-GET the first 16 KiB of each candidate and parse its headers with
     `scripts/vorbis_floor1.py`. Two kinds of file are dropped:
     - 508 files whose setup header also defines a floor1 with
       multiplier 4. In those, some modes would put Y[0] on a different
       6-bit lattice.
     - 46 files whose Ogg container interleaves a second logical stream.
     That leaves **951 eligible files** (10.48 GB). In each, every floor is
     floor1 with multiplier 2, and channel 0 uses one in every mode.
  4. Sort by title and keep every 7th file (offset 0): 136 files.
  5. Drop 1 upstream original whose own bytes are corrupt:
     `File:Hugo "Hurley" Reyes.ogg` (SHA-1 `7df9bb4c...`). Its SHA-1 matches
     the Commons API, but the Ogg page CRC fails on page 547; ffmpeg reports
     the same CRC mismatch. It is pinned in `discover.sh` (`UPSTREAM_CORRUPT`)
     instead of relaxing the fail-hard reader. This leaves **135 pinned files,
     1,479,919,952 bytes, about 37.3 hours of speech**.
  6. At build time, 5 more files are excluded by the silence rule below.
     They are Joseph Barondess, Klaus Schwab, Lev Landau, Royal Automobile
     Club of UK and Sydney article, with 50-74% sentinel packets. That leaves
     **130 samples and 10,888,645 values**.
- Mono only. Stereo is excluded for homogeneity, even though only channel 0
  would be read.
- Encoders in the subset: libVorbis 20020717 (25 files), 20040629 (52),
  20050304 (3), 20070622 (28), 20120203 (10), 20150105 (8) and 20200704 (10)
  in the 136-file stride subset. Among the 130 emitted samples: 20040629 (51),
  20070622 (28), 20020717 (25), 20120203 (10), 20200704 (10), 20050304 (3),
  20150105 (3).
  Nominal bitrates: mostly 96 kbps (104 files), 240 kbps (14), 86 kbps (13),
  and a few 110-192 kbps.
- Licenses of the 130 emitted samples: CC BY-SA 3.0 (106), CC BY-SA 4.0
  (11), CC BY 3.0 (4), CC BY-SA 2.5 (3), CC0 (3), Public domain (3).

## License and attribution

Rights are per file, taken from each Commons file page through the API
`extmetadata`. `sources.tsv` pins `license_short_name`, `license_url` and the
`artist` text (speaker and article-author credit) for every file. Each index
row carries `source_title`, `source_url` and `license_short_name`.
`download.sh` first re-queries the Commons API for all pinned page ids, in
batches of 50. It aborts if any file's current LicenseShortName differs
from the pinned value or is not in the allowlist. It also aborts if a
file's current SHA-1 or size differs, which would mean a re-upload.

## Decode

`scripts/vorbis_floor1.py` is the build reader. It is pure-stdlib Python and
follows the Vorbis I specification:

- Ogg pages: capture pattern, version, CRC-32, a single serial number,
  contiguous sequence numbers, BOS first and EOS last, and continuation
  flags that agree with the packet state. Packets can span pages. The CRC is
  computed through zlib on bit-reversed bytes and checked against a
  table-driven reference in the self-test.
- Identification and comment headers.
- Setup header, read LSB-first:
  - codebooks: ordered, sparse and dense length lists; lookup types 1 and 2
    value tables, with `lookup1_values` computed exactly;
  - time placeholders;
  - floor0 and floor1 configurations;
  - residues 0, 1 and 2 with cascade books;
  - mappings: submaps, coupling (ilog(channels-1)-bit fields), reserved
    bits, mux, and submap floor/residue;
  - modes;
  - the framing bit. It must be followed by no extra byte.
- Audio packets:
  - the packet-type bit, which must be 0;
  - the mode number, ilog(modes-1) bits;
  - the previous/next window flags for long blocks;
  - then channel 0's floor: mapping `mux[0]` selects the submap, and the
    submap selects the floor. The reader takes the floor1 nonzero bit and,
    if it is set, reads Y[0] as ilog(128-1) = 7 raw bits. Y[0] comes before
    any Huffman-coded post, so no entropy decoding is needed.

Every irregularity is fatal. `scripts/verify_reader.py` is a separate
implementation: a page table plus lacing-extent pass, and a big-integer bit
cursor. `verify.sh` uses it to re-derive every sample and requires byte
equality.

`scripts/selftest.py` builds synthetic Ogg Vorbis streams from scratch and
runs them through both readers:

- 12 codebooks covering lookup types 0, 1 and 2, including lookup1 boundary
  cases (1000 entries x 3 dimensions, 81 x 4, 256 x 8);
- floor0, and floor1 with subclass counts 0-3 and multipliers 1-4;
- residues 0, 1 and 2 with cascade high bits;
- 1, 2 and 6 channels with coupling and multi-submap mux;
- packets that span pages, including packets of exactly 255·k bytes.

It also checks that corruptions are rejected: a CRC flip, truncation,
trailing data, a missing EOS, floor0 on channel 0, a broken codebook sync,
trailing setup bytes, and a header packet in the audio section. Mutation
checks during authoring confirmed that it catches lookup1 miscounts, cascade
misreads, window-flag offsets and wrong mapping selection.

## Output

- `samples/wikimedia_commons_spoken_enwiki_vorbis_floor1_y0_u8/vorbis_floor1_y0_u8/<pageid>_<sha1[:12]>.u8`
  holds raw uint8 values, one file per recording, in packet order.
- `index/wikimedia_commons_spoken_enwiki_vorbis_floor1_y0_u8/samples.jsonl`
  has one row per sample. Besides the standard fields, each row carries:
  - min/max over all values, and min/max over real codes;
  - the sentinel count, and the short- and long-block counts;
  - the sample sha256;
  - provenance: source title, page id, SHA-1 and URL, license, vendor and
    nominal bitrate.
- `filtered/.../build_stats.json` gives the totals and lists the excluded
  files.

Exclusion rule, applied the same way by build and verify: a file is dropped
if it has fewer than 1000 audio packets, or if one code fills at least 50%
of its packets (silence-dominated).

## Caveats

- Encoder heterogeneity. The libVorbis builds span 2002-2020, and nominal
  bitrates run from 86 to 240 kbps. Pinning mono, 44.1 kHz, the reference
  encoder and floor1 multiplier 2 keeps a single 7-bit lattice and a single
  semantics. Bitrate can still shift the statistics somewhat.
- The 255 sentinel is a structural value of the bitstream, not fill. In
  the realized output it covers 42,202 of 10,888,645 values (0.39%). 81 of
  the 130 samples have none, and the largest per-sample share is 6.2%. The
  5 recordings where digital silence covers at least 50% of packets are
  excluded.
- Realized code range: 0..105, with 105 distinct codes. The distribution is
  unimodal, peaking around 70-72, and no sample has fewer than 32 distinct
  values.
- The extraction ratio is about 1 kept byte per 100-150 downloaded bytes.
  The field is spread over every packet, so no leaner source exists.
- Nearest local family: `internetarchive_librivox_mp3_granule_global_gain_u8`,
  also codec side information from read speech. It is a different codec
  (MPEG-2 Layer III) and a different parameter (the quantizer step exponent
  per granule, not a spectral-envelope post), from a different archive. In
  the scout's Strict v2 probe it was not among the nearest neighbours
  (nearest family `imos_atf_acoustic_tag_pressure_adc_u8` at fdist 0.282).
- Wikimedia throttles bursts with HTTP 429. download.sh uses one connection
  by default and resumes with growing back-off.
