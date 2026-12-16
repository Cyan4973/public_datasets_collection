# Spiking Heidelberg Digits (SHD v1.0): cochlea-model spike firing times, float16

Source: <https://zenkelab.org/datasets/shd/> (Zenke Lab; formerly
compneuro.net). License: CC BY 4.0. The upstream `README.md` says "The data
sets are licensed under the [Creative Commons BY 4.0 license]". Cite Cramer,
Stradmann, Schemmel and Zenke, IEEE TNNLS 2020, doi:10.1109/TNNLS.2020.3044364.

## What is collected

SHD turns about 10k recordings of spoken digits from Heidelberg Digits ("zero"
to "nine" in English, "null" to "neun" in German, several speakers) into spike
trains. The conversion is the published 700-channel `lauscher` cochlea model: a
hydrodynamic basilar-membrane model, a transmitter-pool inner-hair-cell model
and a layer of bushy cells. Each utterance is one row of the PyTables VLArray
`spikes/times`. The row holds the firing time, in seconds, of every spike of
the utterance across all channels, in non-decreasing order, stored upstream
as IEEE binary16.

- One primary series, `shd_spike_times_f16`: one sample per utterance (one
  `spikes/times` row), with the binary16 words copied unchanged. The upstream
  datatype is little-endian.
- Scope: all rows of the train and test files, 8,156 + 2,264 = 10,420
  utterances. The upstream README table says 8,332/2,088; the files hold
  8,156/2,264, which gives the same total. Both splits come from one
  generation process, so they form a single series and are told apart in the
  index (`split`).
- Realized size: 82,625,050 values in 10,420 samples, 165,250,100 bytes
  (train 63,993,588 values, test 18,631,462). Median 7,706 spikes per
  utterance; times range from 0 to 1.369140625 s. About 69% of consecutive times
  are exactly equal, because simultaneous spikes on different channels share
  a binary16 value.
- Not emitted:
  - `spikes/units`, the channel id 0-699 of each spike. It is an ID stream.
  - The sibling Spiking Speech Commands (SSC) files.
  - `hd_audio.tar.gz` and the `.zip` duplicates.
  - The per-speaker `extra/meta_info` data.

  `labels` (digit id 0-19) and `extra/speaker` are copied into the sample
  index as metadata only.

## Pipeline

- `download.sh` fetches `README.md` (pinned by sha256, license sentence
  checked) and `md5sums.txt` (entries checked). It fetches the two `.h5.gz`
  files resumably and checks them for the pinned size and md5, the gzip
  ISIZE, and an HDF5 superblock v0 whose EOF address equals the pinned
  decompressed size. Download total is 168,981,873 bytes.
- `build.sh` first runs `scripts/selftest.py`, a synthetic test that covers:
  - shuffle and binary16 decoding;
  - a GCOL and two-level chunk B-tree vlen pipeline that honours filter masks;
  - superblock, group and object-header parsing.

  It then gunzips each file to `extracted/` with the Python `gzip` module,
  checking the size and CRC. Decoding is done by `scripts/shd_h5.py` (pure
  stdlib): superblock v0, old-style groups, then the v1 object header of
  `spikes/times`. The header is checked against the exact pinned datatype
  message (vlen of a class-1 float, size 2, little-endian, 1-5-10 bit layout,
  bias 15) and the pinned row count. The decoder then follows the v1 chunk
  B-tree (chunks of 32,768 `hvl_t`, shuffle with element size 16 plus
  deflate), applies inflate and then unshuffle, and resolves each 16-byte
  `hvl_t`: a u32 length, a u64 GCOL address and a u32 index. Collections are
  cached per address, because times and units objects are interleaved inside
  shared collections. The referenced global-heap object is written as one
  sample.
- Value policy:
  - Fatal: NaN or Inf, a set sign bit (including -0.0), a time above 10 s, a
    row that is not non-decreasing, or a mismatch between the heap-object size
    and the `hvl_t` length.
  - Dropped (listed in `build_stats.json`): rows with fewer than 2 spikes or a
    single distinct time. None are expected.
- `verify.sh` re-validates the downloads and re-streams each `.gz` through
  `zlib`, requiring the extracted HDF5 to be byte-identical. It re-decodes
  every row and re-applies the policy on the raw uint16 bit patterns: for
  non-negative finite binary16, integer order equals float order. Min and max
  are recomputed with an independent bit-level binary16 decoder. It also
  checks byte identity, index fields, stale files, the floors, the 1 GB cap,
  and the manifest's `sample_count` and `total_size_bytes`.

## Authoring validation

The reader was checked against a 4 MiB prefix of `shd_test.h5.gz`
(8.7 MB decompressed). The prefix holds all group and dataset metadata. The
file's only `spikes/times` chunk sits at the end, so a shuffle+deflate chunk of
`hvl_t` refs to the real GCOL objects found in the prefix was spliced in, and
the result was decoded end to end. Row 0 has 11,273 values starting 0.0,
0.001625, 0.001625, 0.002375 (matching the scout probe), its maximum is
0.7305 s, and it is non-decreasing. The 245 real times rows reachable this way
all passed the policy (maximum 1.148 s).

The full build confirmed this: `test_00000.bin` has exactly those 11,273
values (maximum 0.73046875 s). All 10,420 rows pass the policy and none are
dropped. Rows hold 2.6 k to 14.7 k spikes; in a 1-in-50 sample of rows,
about 68% of consecutive words are equal.

## Notes for review

- The spikes come from a model, but they are the upstream's published,
  versioned representation of real speech recordings, not a local
  numericization. The values are the stored binary16 words.
- Novelty: the corpus has no neuromorphic or event-based audio family. The
  existing f16 families are optical flow, normals, EXR, weights and
  activations. This series is instead a monotone timestamp list with heavy
  exact repeats.
