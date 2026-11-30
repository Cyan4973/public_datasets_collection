# CMU ARCTIC BDL: electroglottograph (laryngograph) channel, 32 kHz, int16

The CMU ARCTIC databases (Kominek and Black, 2003-2004) were recorded with a
laryngograph next to the microphone. The `orig/` "WAVEGG" releases keep the
original 2-channel 32 kHz 16-bit RIFF files: channel 0 is speech, channel 1 is
the electroglottograph (EGG). This recipe keeps **only the EGG channel** of the
US English male speaker `bdl`, one sample per utterance.

An EGG measures the electrical admittance across the larynx between two neck
electrodes. Because it rises with vocal-fold contact area, voiced speech shows
quasi-periodic glottal pulses at F0 (sharp closing edge, slower opening phase)
on a slowly drifting baseline. Unvoiced stretches and pauses show only the
baseline and noise. This is a separate transducer and signal class from
microphone audio (`pcm_audio`) and from surface biopotentials (ECG/EMG).

- 1131 utterances (`arctic_a0001`-`a0593` minus `a0507`, which is absent
  upstream; `arctic_b0001`-`b0539`)
- realized: 1131 samples, 108,029,154 int16 values, 216,058,308 bytes. Median
  94,080 values (~2.9 s) per utterance; range 40,320-192,639 values
- channel-identity check: 0 files skipped; EGG roughness max 0.0226, speech
  roughness min 0.113, smallest speech/EGG ratio 5.70 (threshold 3)
- download: one zip, 379,550,478 bytes

## Source and rights

- Zip: <http://festvox.org/cmu_arctic/cmu_arctic/orig/cmu_us_bdl_arctic-WAVEGG.zip>
  (Last-Modified 2003-09-15, plain HTTP only; HTTPS was refused at probe time)
- Project: <http://festvox.org/cmu_arctic/>
- Citation: John Kominek and Alan W Black, "The CMU Arctic speech databases",
  5th ISCA Speech Synthesis Workshop, Pittsburgh, 2004.
- Licence: CMU ARCTIC voice licence, permissive and BSD-like, "free for use for
  any purpose (commercial or otherwise)". The notice ships inside the zip as
  `cmu_us_bdl_arctic/COPYING` and is reproduced verbatim below, as its
  condition 1 requires. `download.sh` checks the text is present.

```
This voice is free for use for any purpose (commercial or otherwise)
subject to the pretty light restrictions detailed below.

############################################################################
###                                                                       ##
###                     Carnegie Mellon University                        ##
###                         Copyright (c) 2003                            ##
###                        All Rights Reserved.                           ##
###                                                                       ##
###  Permission to use, copy, modify,  and licence this software and its  ##
###  documentation for any purpose, is hereby granted without fee,        ##
###  subject to the following conditions:                                 ##
###   1. The code must retain the above copyright notice, this list of    ##
###      conditions and the following disclaimer.                         ##
###   2. Any modifications must be clearly marked as such.                ##
###   3. Original authors' names are not deleted.                         ##
###                                                                       ##
###  THE AUTHORS OF THIS WORK DISCLAIM ALL WARRANTIES WITH REGARD TO      ##
###  THIS SOFTWARE, INCLUDING ALL IMPLIED WARRANTIES OF MERCHANTABILITY   ##
###  AND FITNESS, IN NO EVENT SHALL THE AUTHORS BE LIABLE FOR ANY         ##
###  SPECIAL, INDIRECT OR CONSEQUENTIAL DAMAGES OR ANY DAMAGES            ##
###  WHATSOEVER RESULTING FROM LOSS OF USE, DATA OR PROFITS, WHETHER IN   ##
###  AN ACTION OF CONTRACT, NEGLIGENCE OR OTHER TORTIOUS ACTION,          ##
###  ARISING OUT OF OR IN CONNECTION WITH THE USE OR PERFORMANCE OF       ##
###  THIS SOFTWARE.                                                       ##
###                                                                       ##
############################################################################
###                                                                       ##
###  See http://www.festvox.org/cmu_arctic/ for more details              ##
###                                                                       ##
############################################################################
```

**Modification notice (condition 2).** Each sample is channel 1 of the original
WAV, de-interleaved. The RIFF header and channel 0 (speech) are dropped, and no
sample value is changed. The authors are Carnegie Mellon University, John
Kominek and Alan W Black.

The release README describes the channels as: "orig/ stereo signal plus
Electroglottograph at 32KHz, RIFF headered ... `ch_wave -c 0 ... -o
wav/arctic_a0001.wav`, `ch_wave -c 1 ... -o lar/arctic_a0001.lar`". Channel 1
is the laryngograph (`.lar`).

## Integrity (plain HTTP)

`download.sh` fetches the zip with `curl -C -` and checks:

- the size: 379,550,478 bytes
- the SHA-256 of the central directory and EOCD, pinned at authoring from a
  range read (bytes 379,439,117 to the end):
  `7c657cb67be2568e1dbc1d86d377cd0b85588ab6f2f20a0c74f47b011842eb5d`. This fixes
  every member's name, sizes and CRC-32.
- the exact member set: 1131 WAVs, README, COPYING, `etc/txt.done.data` and
  directory entries
- the CRC-32 of every member (`zipfile.testzip`)
- the COPYING text
- the PCM / 2 ch / 32000 Hz / 16-bit header of every WAV

- the whole-file SHA-256, pinned from the first download (2026-11-30):
  `f7576090cd53fa02f5823c3d02932c7dae8303017059133fc5c849bca216be37`

## Conversion

`scripts/egg.py` reads each `orig/arctic_*.wav` with `zipfile`, which checks
CRC-32. It walks the RIFF chunk list instead of assuming a 44-byte header. It
asserts a single `fmt ` chunk with format tag 1, 2 channels, 32000 Hz, 16 bit,
block align 4. It then reads the `data` chunk as int16 frames, keeps the values
at odd positions (channel 1), and writes them as little-endian int16 to
`samples/<id>/bdl_egg_laryngograph_32khz_i16/arctic_xNNNN.bin`. Chunks other
than `fmt `/`data` are tolerated and logged; none were seen in the probed files.

**Channel-identity check (per file).** roughness(ch) = mean|x[k+1]−x[k]| /
mean|x−mean(x)|. The EGG is far smoother relative to its amplitude than
speech. In the probes, `a0001` gave 0.0147 (EGG) vs 0.2406 (speech) and
`b0539` gave 0.0151 vs 0.1858. A file is kept only when roughness(ch1) × 3 ≤
roughness(ch0). Failing files are skipped, never re-assigned, and listed in
`filtered/<id>/build_summary.json`. More than 11 skips (1%) aborts the build.

**Degenerate policy.** Fewer than 256 distinct values, one value above 50% of
frames, or fewer than 1000 frames drops the file (logged).

**Missing values / saturation.** PCM has no fill value, and every frame is
emitted. The laryngograph saturates at both ADC rails in some files: the probed
`a0001` has 182 of 112,960 values at −32768, and `b0539` has none. These
values are kept unchanged. Per-file counts are in the index
(`clip_count_neg32768`, `clip_count_pos32767`), and the totals are in
`build_summary.json`. Realized (build 2026-11-30): **39,020 values at −32768
in 292 files** and **48,683 values at +32767 in 173 files**, together 0.081% of
the 108,029,154 values.

## Verification

`scripts/verify_egg.py` is independent of the builder:

- it parses the EOCD and central directory by hand, re-checks the pinned
  central-directory hash, and inflates each member from its local header with
  `zlib` (CRC-32 checked)
- it decodes the WAV with the stdlib `wave` module, de-interleaves channel 1
  by byte slicing, and byte-compares it with the emitted sample
- it re-applies the identity and degenerate policies
- it checks every index field and the manifest `sample_count` /
  `total_size_bytes`

## Homogeneity and scope

One speaker, one recording session and rig, one laryngograph, one format
(32 kHz, 16 bit) and one channel. The jmk and slt WAVEGG zips are deliberately
excluded, because they are different speakers (F0 regime) and sessions. The
whole bdl population is taken; nothing is subsampled.

## Files

- `download.sh`: fetches and validates the zip (`scripts/validate_zip.py`)
- `build.sh`: runs `scripts/egg.py`
- `verify.sh`: runs `scripts/verify_egg.py`
- `discover.sh`: metadata-only probe showing how size, central-directory hash
  and inventory were pinned
