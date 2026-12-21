# BrainCo CoMaR RevoHuman — right-glove 241-point tactile force (float32)

Full-episode tactile force arrays from the right-hand BrainCo full-finger
tactile glove worn during bimanual human dexterous-manipulation demonstrations.
One sample per demonstration episode: one episode is pinned for each of the 99
task folders of the release, and 98 are emitted (one all-zero episode is
excluded, see below).

- Source: <https://huggingface.co/datasets/BrainCoTech/BrainCo-CoMaR-RevoHuman>,
  pinned at commit `f7fb36d40e621c621c76dab4bfc1b633e756ac17` (the repository is
  still growing; every URL uses the commit hash).
- License: **CC BY 4.0**. The dataset card says: "The dataset is released under
  the Creative Commons Attribution 4.0 International license (CC BY 4.0). The
  license covers every file in this repository: the episodes, ..." and "You may
  use the data for any purpose, including commercial purposes". The HF repo tag
  is `license:cc-by-4.0`, and every MCAP stores `license = CC-BY-4.0` in its
  episode metadata. `download.sh` pins the card by sha256 and checks the grant
  sentence.
- Attribution: "BrainCo CoMaR RevoHuman, by BrainCo, licensed under CC BY 4.0.
  https://huggingface.co/datasets/BrainCoTech/BrainCo-CoMaR-RevoHuman"

## What is emitted

One primary series, `tactile_right_force_f32`:

- Topic `/revohuman/pair/tactile_right`, type `revohuman_msgs/msg/TactileArray`
  (`std_msgs/Header header`, `float32[] data`), about 215 Hz.
- FORMAT.md: "`data[241]`, float32, force per tactile point in N". Points 0–56
  are the thumb, 57–105 the index finger, 106–154 the middle finger, 155–203 the
  ring finger and 204–240 the little finger (the layout is in
  `hand_model/41f875bf/tactile-flat.json`).
- Each sample is one episode's frames × 241 values, frame-major in `log_time`
  order, raw little-endian IEEE-754 binary32. Path:
  `samples/<id>/tactile_right_force_f32/<task>__<episode>.f32`.
- Realized scope: 98 samples, 595,601 frames, 143,539,841 values, 574,159,364
  bytes. Per sample: 1,226 to 67,430 frames (median 3,972), 5.7 to 314 s of
  demonstration. Per-sample peak force ranges from 0.087 N to 10.08 N.

**Width honesty.** float32 is the publisher's documented native dtype. The
4-byte values are copied bit-for-bit from the CDR payload, with no rescaling,
rounding or integer re-encoding. Nonzero forces sit on a 0.001 N decimal grid
(e.g. 0.007 N up to a few N). Because the grid is decimal, the values are not
binary-exact: probes found only about 0.5% of nonzero values to be
f16-representable. The raw float32 bits are therefore what the sensor pipeline
actually publishes. The recipe does not re-encode them as mN integers, which
would be a local numericization.

**Sparsity.** Exact `0.0` means no contact on that taxel, and these zeros are
kept. In the realized output, 99.13% of all values are exact zeros. The
per-sample zero fraction ranges from 96.74% to 99.97% (median 99.50%). This
is the real signal: at any instant only a few of the 241 taxels touch the
object. Build and verify record the per-sample and overall zero fraction in
`samples.jsonl` and `filtered/<id>/build_stats.json`.

**Exclusion of all-zero episodes.** The pinned episode of
`reposition_remote_in_hand_for_button_press` (`episode_000238`, 3,518 frames)
has no nonzero right-glove value at all. In the same chunks the left glove
registers only 205 nonzero values, with a peak of 0.181 N. A sample that is
all zeros carries no information and fails the degeneracy rule, so it is not
emitted. This is the only exclusion rule, and the pinned episode is not
replaced: replacing it would need another download, so that task contributes
no sample. Build lists the excluded episode in `build_stats.json`. Verify
independently re-derives every pinned episode that has no index row and fails
unless its right-glove stream is all zeros.

**Not emitted.** The left glove (`tactile_left`) has the same sensor, layout,
unit and rate: it is a symmetric sibling, so one representative hand is kept.
Also not emitted: joint_states (float64), IMU, poses, tf, camera_info, and all
video. Image chunks are never downloaded.

## Episode selection (deterministic)

`discover.sh` documents the rule and produced `episodes.tsv`. For each of the
99 `revohuman/<task>/` folders at the pinned revision, it sorts the episode
MCAPs by (LFS size, path) and takes index `(n-1)//2`, the lower-median file.
Video dominates the file size, so this picks a median-duration episode without
opening any file. `episodes.tsv` pins, per episode:

- the MCAP path, size and LFS sha256;
- the annotation JSON size and git-blob SHA-1;
- the MCAP `summary_start`, plus the summary-section size and sha256;
- the tactile_right channel id and its MCAP Statistics message count;
- the number and total bytes of the tactile-bearing chunks.

## Download (selective byte ranges)

Whole episode MCAPs total 19.9 GB, mostly uncompressed H.264/JPEG image
chunks, so `download.sh` never fetches them whole. Per episode it fetches:

1. `<episode>.json` (git-blob SHA-1 pinned). It must name the task, the episode
   and the pinned MCAP sha256.
2. Bytes 0–7: the leading MCAP magic.
3. `[summary_start, EOF)`: size and sha256 pinned. The trailing magic, the
   footer and the footer summary CRC32 are re-checked.
4. Exactly the Chunk records whose ChunkIndex lists the tactile_right channel.
   These are zstd chunks that also carry IMU, joint, pose and left-tactile
   messages: 12,857 chunks, 530,937,645 bytes in total. curl fetches them with
   range GETs (`--parallel`, resumable per chunk; `max-filesize` guards
   against a non-range 200 response). Each chunk is checked for opcode
   `0x06`, exact record length, zstd decompression with Python 3.14's stdlib
   `compression.zstd`, uncompressed size and uncompressed CRC32 before it is
   kept.

The expected total is 538,751,288 bytes, plus 0.36 MB of JSON and docs. The
whole-file LFS sha256 cannot be checked without the full file. Identity rests
on the commit-pinned URL, the pinned summary-section sha256 (which contains
every chunk's offset and length), the per-chunk CRC32s, and the annotation JSON
that cross-references the MCAP sha256.

## Build

`scripts/build_samples.py` uses only local files and the pure-stdlib
MCAP/CDR reader in `scripts/revohuman_mcap.py`. For each episode it:

- decodes the tactile chunks and iterates the Message records (op `0x05`) of
  the channel;
- parses the CDR: CDR_LE encapsulation `00 01`, `int32 sec`, `uint32 nanosec`,
  the `frame_id` string (must be `revohuman_pair`), alignment to 4, then
  `uint32 count`, which must be 241, then 241 float32;
- requires `header.stamp == log_time`, as FORMAT.md states;
- requires the decoded frame count to equal the MCAP Statistics count;
- sorts by (`log_time`, chunk offset, in-chunk position);
- rejects NaN, ±Inf and negative forces.

An episode whose right-glove stream has no nonzero value at all is excluded
and recorded; this applies to 1 of the 99 pinned episodes.

## Verify

`scripts/verify_samples.py` re-derives every sample from the downloads with an
independent inline CDR parser. This parser assumes the fixed 1000-byte message
layout and checks the encapsulation, `frame_id`, count, stamp and Statistics
count. Verify then:

- compares the bytes and the sha256 with the emitted files;
- re-checks the missing-value policy;
- re-checks the index fields and min/max/zero fraction;
- re-checks the manifest `sample_count` and `total_size_bytes`, one sample per
  task, the 1 GB cap and the floors;
- rejects constant samples, contact-free samples and samples with fewer than
  10 distinct values.

## Requirements

Python ≥ 3.14 (stdlib `compression.zstd`) and curl. There is no fallback: if
`compression.zstd` is missing, the scripts stop with `needs_tooling`. A
synthetic MCAP self-test was run at authoring time. It covers two zstd chunks
with out-of-order frames, a left-hand channel, an uncompressed left-only chunk,
and CRC, NaN, Inf, negative, count and endianness rejections, and matches the
input byte-for-byte.

## Novelty

`novelty.py --terms tactile haptic brainco revohuman` finds no recipe,
registry entry or downstream family. The nearest robotics families are dense,
smooth joint-state and force/torque series (e.g. the Unitree G1 f32 joint
states and the MST pHRI f64 force/torque). The nearest sensor-array families
are `physionet_pmd_vista_fsa_pressure_map_u16`, a 64 × 32 bed-mat pressure map
of integer ADC counts at 1 frame/s from people lying still, and
`physionet_gaitndd_fsr_foot_force_i16`, a single FSR channel per foot. This
series differs from both: it is a ~215 Hz, 241-taxel float32 hand-contact
array, very sparse (about 99% zeros) and decimally quantized, recorded during
active manipulation.
