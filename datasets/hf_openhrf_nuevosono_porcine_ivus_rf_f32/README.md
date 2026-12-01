# hf_openhrf_nuevosono_porcine_ivus_rf_f32

Raw intravascular-ultrasound (IVUS) RF frames from the Mosaic Intelligence /
NuevoSono in-vivo porcine study. The data come from the `mosaic-nuevosono` subset of the Hugging
Face dataset [nvidia/Open-H-RF](https://huggingface.co/datasets/nvidia/Open-H-RF/tree/main/mosaic-nuevosono),
pinned at revision `4d1c88e8898a68f2d91e09c4b0259fc9638a72fc`, and are licensed CC BY 4.0.

One sample is one natural record: a full catheter rotation of a rotating single-element
30 MHz transducer sampled at 1 GHz. That is `n_tx` A-lines (360 or 540) x 8,192
fast-time samples, native little-endian IEEE float32, unchanged from
`tracks/track_0/data/raw_data[frame]`.

| | |
|---|---|
| Acquisitions | all 9 (3 untracked counterclockwise `15_*`, 6 tracked clockwise `22_*`) |
| Frames kept | 30 of 1,010: 4 per 360-line acquisition, 3 per 540-line acquisition, evenly spaced (`n_frames*k//(K+1)`) |
| Sample shapes | 18 x `[540, 8192]` (17,694,720 B) + 12 x `[360, 8192]` (11,796,480 B) |
| Primary output | 30 samples, 115,015,680 float32 values, 460,062,720 bytes |
| Download | about 366 MB: 78 HDF5 chunks (365,029,533 B) + about 1.2 MB of metadata blocks, README and listing; never a whole file |

## Source and license

- The `mosaic-nuevosono/README.md` card (pinned revision) declares `license: cc-by-4.0` and
  "Creative Commons Attribution 4.0 International (CC BY 4.0). Retain attribution and
  identify modifications when reusing the data." Every file also carries `metadata/credit` =
  "Mosaic Intelligence - NuevoSono IVUS porcine dataset (CC BY 4.0)". `download.sh` checks
  the card, and `zea_plan.py` checks the credit string in each file.
- Modifications: a subset of frames is extracted from raw_data only, and the blosc chunks are
  decoded with their HDF5 padding dropped. The values themselves are unchanged.
- The data are from a porcine animal study, with no human subjects and no PHI.

## Pipeline

1. `download.sh` (curl only):
   - Fetches the card and the tree listing. Every file must be listed with the pinned size
     and LFS sha256 from `acquisitions.tsv`. A cached listing is reused if it still
     validates, because the anonymous tree API rate-limits.
   - Fetches the HDF5 metadata as aligned 16 KiB range reads, in rounds driven by
     `scripts/zea_plan.py missing`.
   - Writes `plan.tsv` with `zea_plan.py plan`, after checking the probe name, credit,
     rotation, 1 GHz / 30 MHz, shape, IEEE float32 properties, chunk shape
     `(1, 256, 8192, 1, 1)`, blosc cd_values `(2,2,4,8388608,7,2,5)` and filter mask 0.
   - Range-GETs every planned chunk. Each must be a complete blosc1 frame: flags 0x94,
     typesize 4, nbytes 8,388,608, and blocks that tile the frame.
2. `build.sh` runs the parser self-test (`scripts/selftest.py`), then `scripts/build_samples.py`:
   - Each chunk is blosc-decoded: each 512 KiB block goes through the zstd CLI, then a
     pure-Python bit-unshuffle with typesize 4.
   - The 2 or 3 chunks of a frame are concatenated in A-line order and cut to
     `n_tx * 8192` values. Rows 360-511 or 540-767 are HDF5 chunk padding, and only the
     blocks covering valid rows are decoded.
   - Each frame is written as `<acquisition>_f<frame>.bin`, alongside
     `index/<id>/samples.jsonl` (per-sample shape, `n_tx`, rotation, chunk addresses,
     min/max computed from the stored float32 values, distinct count, zeros, sha256) and
     `filtered/<id>/ingest_stats.json`.
3. `verify.sh` (`scripts/verify_samples.py`):
   - Re-resolves every chunk location from the cached metadata.
   - Rebuilds 4,096 float32 bit patterns per frame directly from the zstd-decompressed bit
     planes, without the bulk unshuffle.
   - Proves that the dropped rows are all-zero padding.
   - Checks RF structure: adjacent samples differ less than samples 16 ns apart (half a
     30 MHz period), and each frame shows the transducer ring-down.
   - Recomputes every statistic, the content rules and every index field, and checks the
     manifest totals.

Content rules (shared, `scripts/common.py`): a frame with a constant A-line is excluded,
with the exclusion logged. The following are fatal:
- NaN/Inf values
- fewer than 10,000 distinct bit patterns
- a modal value above 1%
- zeros above 1%
- more than 0.1% of the values at the frame min or max (clipping)
- duplicate frames

## Homogeneity

The scanner (NuevoSono IVUS), transducer (30 MHz single element), sampling rate (1 GHz),
`n_ax` (8,192), study and value scale are the same in every file. Frames differ only in:
- `n_tx`: 360 vs 540 A-lines per rotation, which is the angular sampling. The lattice,
  units and A-line content are the same.
- rotation direction.

Both `n_tx` groups are kept in one series, with `n_tx` recorded per sample. In probes,
a 360-line frame had min -0.91, max 0.98 and about 281k distinct values in 2.95 M. There
are no NaNs and no saturation (one value each at the frame min and max), and zeros are
under 0.004%.

## Probe evidence (2026-11-30)

- Tree listing: 9 files, 13,756,334,080 bytes, matching the card.
- Metadata of all 9 files resolved with this parser. All share the same raw_data dtype,
  chunking and filter. The stored sizes of the planned chunks sum to 365,029,533 bytes.
- Decoding the frame-12 chunks of `15_10_50_19` (6,604,845 + 2,688,110 B):
  - The blosc header is v2, flags 0x94, typesize 4 and blocksize 524,288. The padded
    blocks are 34-byte zstd frames of zeros.
  - A full 8 MiB chunk decodes in about 0.3 s.
  - The first A-line begins with the ring-down (-0.84, -0.89, -0.90, ...). The RMS falls
    from 0.65 at sample 0 to about 0.01 by sample 8,000.
- End-to-end build and verify ran on a scratch copy restricted to `15_10_50_19` (4 frames,
  real chunks). Everything passed except the deliberate 5-sample floor. A flipped bit in a
  sample and a wrong padding boundary were both rejected.

## Notes and caveats

- There are only 9 acquisitions (one animal study). Taking more frames per acquisition
  would add rotations from the same pullbacks.
- The sizing (30 frames, 460 MB) follows the screener's request for roughly 300-500 MB.
- The B-mode `image`, segmentation masks, coordinates, scan vectors and pullback positions
  are not collected.
