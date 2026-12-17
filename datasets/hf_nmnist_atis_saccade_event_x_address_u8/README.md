# N-MNIST ATIS saccade recordings: TD-event X addresses (uint8)

N-MNIST (Orchard et al. 2015) is the MNIST handwritten-digit set re-recorded by
an ATIS asynchronous event camera. The sensor was mounted on a pan-tilt unit
that made three ~100 ms micro-saccades (two diagonal, one horizontal) in front
of each digit shown on an LCD monitor. Each recording is a flat list of 40-bit
change-detection (TD) events cropped to a 34x34 pixel window:

```
bits 39-32 X address   bits 31-24 Y address   bit 23 polarity   bits 22-0 timestamp (us)
```

This recipe emits the **X (column) address of every event**, unchanged, in file
(time) order, as one raw `uint8` sample per recording, for **all 10,000
Test-split recordings** (42,036,067 values; median ~4,250 events per sample,
range 742-7,869).

## Source and licence

- Mirror used: Hugging Face `Blackrose900/N-MNIST`, pinned revision
  `e3258ce36600068ff896b6df5a177d20d38d5163`. The authors' original is Mendeley
  Data `468j46mzdv` (doi:10.17632/468j46mzdv.1), whose file downloads are
  currently behind a Cloudflare challenge, hence the mirror.
- Licence: **CC BY-SA 4.0**, from the authors' `LICENSE.txt` shipped with the
  files ("This dataset is shared under the Creative Commons
  Attribution-ShareAlike 4.0 license ..."). The HF card front matter says
  `cc-by-4.0`; the recipe follows the stricter shipped text. Cite Orchard, G.;
  Jayawant, A.; Cohen, G. K.; Thakor, N., *Converting Static Image Datasets to
  Spiking Neuromorphic Datasets Using Saccades*, Front. Neurosci. 9:437 (2015).

## Files

- `files.tsv`: pinned inventory (path, size, LFS sha256) of the 10,000 Test files
  (210,180,335 B), produced by `discover.sh` from the HF tree API (paginated
  with `Link: rel="next"`; Test/1 has 1,135 entries, which takes two pages).
- `download.sh`: fetches the 4 small metadata files (pinned sha256) and the
  10,000 recordings with `curl --parallel --parallel-max 4`, retrying with
  backoff (HTTP 429 counts as a transient failure). Each file lands in `*.part`
  and is promoted only once its size and sha256 match. Re-runs skip finished
  files. A final pass checks sha256 and event structure for every file.
- `build.sh` → `scripts/nmnist.py build`: `x = data[0::5]` for each file.
- `verify.sh` → `scripts/nmnist_verify.py`: independent 40-bit-word decoder,
  byte-compares every sample, recomputes the index, checks manifest counts,
  floors, degeneracy.
- `scripts/selftest.py`: synthetic round-trip and rejection tests for both
  decoders (run by build and verify).

## Validation policy

Fatal: size/sha256 mismatch, length not a positive multiple of 5, X or Y > 34
(observed 0..33, i.e. 0-based; 34 is tolerated in case of a 1-based convention),
fewer than 8 distinct X values, or one value above 50 % of a sample.
Timestamp decreases are counted per sample (`ts_decreases` in the index) and
logged, never silently dropped. In 20 probe files spread over all 10 digits
there were none.

## Scope decisions

- Primary series is X only. Y is the symmetric sibling address axis driven by
  the same saccade motion, so it is omitted (one representative per symmetric
  group). Polarity (1 bit) and timestamps (23-bit) are different quantities
  and widths.
- The Test split only (~42 MB primary). Train (60,000 files, ~1 GB download)
  would add more of the same material at much higher fetch cost (60k GETs).
- Novelty: the only local event-camera address family is
  `tumvie_prophesee_gen4_events_xy_u16` (16-bit, Prophesee Gen4 1280x720). This
  is a different sensor (ATIS), a different stimulus protocol (saccades over
  static digits) and the 8-bit width.
