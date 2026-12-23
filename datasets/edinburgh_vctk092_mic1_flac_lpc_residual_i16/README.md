# CSTR VCTK 0.92 mic1 FLAC prediction residuals (int16)

**These samples are the FLAC codec's stored prediction residual, not PCM
audio.** Each sample is the sequence of residuals
`e[n] = x[n] - pred[n]` of every FIXED and LPC subframe of one utterance
FLAC, in frame order, with the warm-up samples left out. The FLACs come from the
[CSTR VCTK Corpus 0.92](https://datashare.ed.ac.uk/handle/10283/3443):
48 kHz, 16-bit, mono studio recordings of read English sentences, from the
`wav48_silence_trimmed` tree, microphone **mic1** (DPA 4035 omni) only.
The selection is 660 utterances: 6 per speaker for all 110 speakers.

## Licence and attribution

CC BY 4.0. Attribution: *Christophe Veaux, Junichi Yamagishi, Kirsten
MacDonald, "CSTR VCTK Corpus: English Multi-speaker Corpus for CSTR Voice
Cloning Toolkit (version 0.92)", The Centre for Speech Technology Research
(CSTR), University of Edinburgh, 2019, https://doi.org/10.7488/ds/2645.*
Copyright (c) 2019 CSTR, University of Edinburgh, Junichi Yamagishi.

The licence evidence is checked on every `download.sh` run:
- DSpace `dc.rights`: "Creative Commons Attribution 4.0 International Public
  License".
- Corpus `README.txt`, COPYING section: "This corpus is licensed under the
  Creative Commons License: Attribution 4.0 International
  http://creativecommons.org/licenses/by/4.0/legalcode".
- The `license_text.txt` bitstream, which is the full CC BY 4.0 legal code.

Copies of `README.txt` and `license_text.txt` are kept under
`downloads/<id>/`.

## Why this material

FLAC stores each 4096-sample block (85.3 ms) as a short integer predictor
plus a Rice-coded residual. The predictor is either a fixed polynomial
(orders 0-4) or a 12-bit quantized LPC of order up to 8. The residual is
whitened speech excitation:
- It is heavy-tailed. Most values sit within a few tens of units, with spikes
  in the thousands at glottal pulses and plosives.
- It is strongly nonstationary. Its scale follows voicing and loudness block
  by block (per-block standard deviation from about 8 to about 1800 in the
  probe file).
- Some short-lag correlation is left over (probe: lag-1 +0.19, lag-2 -0.32).

On the probe file `p262_216_mic1`, the residual had an order-0 entropy of
8.5 bits, against 11.7 bits for the PCM. No accepted recipe holds codec
prediction residuals at any width. The nearest relatives are other
codec-internal fields:
- `ia_hamilton_soundscape_flac_lpc_qlp_coeffs_i16`: the LPC *coefficients*
  of the same libFLAC build, a few values per block, a different statistic;
- MP3 quantized spectral lines (`ia_musopen_kickstarter_mp3_quantized_spectral_lines_i16`);
- JPEG DCT coefficients.

Speech PCM itself is in the corpus as `librispeech_dev_clean_i16`. VCTK PCM
is not in the corpus.

## Source access (no full download)

`VCTK-Corpus-0.92.zip` is 11,747,302,977 bytes (MD5/ETag
`8a6ba2946b36fcbef0212cad601f4bfa`) and supports HTTP Range. It is never
fetched whole.

1. `discover.sh` was run once on 2026-12-22 and wrote `sources.tsv`:
   - It reads the zip tail (12,911,844 bytes): the ZIP64 locator and end
     record, then the 133,135-entry central directory, parsed with the ZIP64
     extra fields.
   - It applies the selection below.
   - For each of the 660 members, it reads a 4 KiB range at the local-header
     offset, because local extra-field lengths differ from the central
     directory. A partial inflate gives the STREAMINFO and vendor.
   - It pins, per member: offsets, sizes, CRC32, `total_samples` and the
     STREAMINFO MD5. All 660 passed the profile check.
2. `download.sh`:
   - re-checks the licence and the bitstream sizes/MD5s;
   - fetches the tail and re-derives the selection, which must equal
     `sources.tsv`;
   - fetches each member with one exact range: 206, exact Content-Range,
     pinned ETag. The range is curl `-r` with `--retry` and a stall-based
     abort, written to a `.part` file.
   - validates each range: local header name, method 8, data offset, DEFLATE
     ending exactly at range end, CRC32 + size, STREAMINFO profile, pinned
     `total_samples`/MD5 and vendor `reference libFLAC 1.3.1 20141125`.
   - stores the inflated FLAC under
     `downloads/<id>/flac/<spk>/<spk>_<NNN>_mic1.flac`.

   About 88 MB of member ranges plus the 12.9 MB tail; no mic2 bytes are
   requested.

## Selection

- All 110 speakers. p280 and p315 have mic1 files but no mic2 files (the MKH
  800 faults the corpus README mentions). Both are kept, because only mic1 is
  used.
- For each speaker, the mic1 files are sorted by name. With `n` files, the
  6 at indices `floor((2i+1) n / 12)`, i = 0..5, are taken. The picks are
  spread over the whole list, not bunched at its start where the shared
  rainbow and elicitation passages sit.
- mic2 (Sennheiser MKH 800) is excluded, as a sibling channel of the same
  recordings.
- 660 pinned files, 101,600,642 PCM samples. Two files are dropped by the
  int16 policy, because a frame's residual leaves int16: `p229_096_mic1`
  (frame 15, [-40317, 20213]) and `p283_040_mic1` (frame 5, [-43228, 27347]).
- Realized output: 658 samples (110 speakers), 101,443,234 int16 values,
  202,886,468 bytes. Residual range [-25680, 32746]. Median 149,911 values per
  sample.
- Subframes: 22,966 LPC (orders 2-8, QLP precision 12 throughout; order 8 is
  the most common) and 2,221 FIXED (orders 0-3). There are no CONSTANT or
  VERBATIM subframes, no wasted-bits subframes and no escape partitions in
  the selection. 157,408 warm-up values are excluded.

## Build and verify

- `build.sh`:
  - runs `scripts/selftest.py`. A stdlib synthetic FLAC encoder writes every
    subframe kind, wasted bits, Rice/Rice2/escape partitions and a short
    final frame. Both decoders must return exactly the written residuals,
    reject a corrupted stream and flag an out-of-int16 residual.
  - decodes every FLAC fully with `scripts/flacres.py`, adapted from the
    accepted Hamilton `flacfull.py`: CRC-8 on every header, CRC-16 on every
    frame, consecutive frame numbers, 4096-sample blocks, PCM MD5 ==
    STREAMINFO MD5.
  - writes the FIXED/LPC residuals as little-endian int16, one file per
    utterance.
  - drops and logs a file with any residual outside int16 (`build_stats.json`
    lists it), never clipping. Any other problem is fatal.
- `verify.sh`:
  - decodes everything again with `scripts/flacbits.py`, an independent
    bit-string decoder with no shared code.
  - requires byte equality with every sample, PCM MD5 == STREAMINFO == pin,
    and the same drop set.
  - checks each sample for >= 256 distinct values and a mode share below 80%.
  - checks index min/max against the stored int16 array, 110 speakers, and
    the manifest totals.
- `build_stats.json` and the index rows hold auxiliary bookkeeping only:
  per-file counts of FIXED/LPC/CONSTANT/VERBATIM subframes, wasted-bits
  subframes and warm-up values.

On the probes, ffmpeg's PCM MD5 for `p362_210_mic1` matched the STREAMINFO
MD5, and both decoders agreed byte for byte on three real files.

## Caveats

- Residuals are encoder-dependent. Only one libFLAC build (1.3.1, blocksize
  4096) is admitted, and any other vendor is rejected.
- If a subframe has wasted bits, its residual is in the shifted domain, as
  stored.
- FIXED order-0 subframes (if any) store `e = x`. They are still the codec's
  residual partition, and their count is recorded.
