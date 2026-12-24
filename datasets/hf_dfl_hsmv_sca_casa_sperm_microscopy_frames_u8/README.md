# HSMV sys-casa: Microptic SCA CASA 200x sperm microscopy frames (uint8)

Native 8-bit grayscale camera frames from the CASA subset of **HSMV: A Dataset
of Human Sperm Microscopy Videos** (NJIT Data Fusion Lab / Ovation Fertility;
Sivri et al., *Scientific Data* 2026, doi:10.1038/s41597-026-08776-x; Hugging
Face `DFL-KamLab`, doi:10.57967/hf/11092, **CC BY 4.0**).

The CASA clips were recorded by a Microptic **Sperm Class Analyzer (SCA)**
computer-assisted semen analysis system. Each one is an uncompressed AVI:
BI_RGB 8 bpp with an identity grey palette, 1280x1024, 30 fps, 900 frames
(30 s), and exactly 1,179,674,112 bytes. A frame shows a dark, very low-noise
counting-chamber field (about 32-36 DN in the probed HC003 frame; the background level varies by clip and preparation) with sparse bright sperm heads and
tails (frame maxima 164-255 DN, median 197). Across the 130 realized frames,
the per-frame minimum is 13-40 DN, the mean 27-72 DN (median 42), and the most
common value covers 5-39% of pixels (median 20%).

## Scope

- Source: HF repo at pinned revision `25ad3109b14619cd526cffa5f139747b9ebc9e22`,
  `sys-casa/rawdata/sub-*/ses-*/*.avi`. It holds 140 clips from 27 subjects.
- Selection: every clip whose JSON sidecar declares `Magnification` `"200"`.
  That is **65 clips**, covering all 27 subjects. The 75 400x clips are
  excluded so the object scale stays fixed. The `sys-opt` clips (Swift
  M10DB-MP microscope + Fujifilm X-T10 consumer camera) are a different
  instrument and are excluded too.
- Per clip: two whole frames, 0-based frames **225 and 675** of the 900
  (7.5 s and 22.5 s into the clip). This rule was fixed before looking at
  any content.
- Output: **130 samples** of 1,310,720 bytes = **170,393,600 bytes**, series
  `sca_casa_200x_frame_u8`.
- Download: about 172 MB of HTTP range requests (header 8 KiB, idx1 14.8 KB,
  and 2 x 1,310,728-byte frame chunks per clip, plus sidecars and the card).
  Whole clips (76.7 GB for the 65) are never fetched.

## Conversion

The AVI pixel values are palette indices, and the palette is verified per clip
to be the identity grey map, so each index is the grey intensity. Each
`'00db'` chunk payload (1280x1024 bytes, no row padding) is written
**unchanged**, in its stored bottom-up DIB row order, as raw uint8 to
`samples/<id>/sca_casa_200x_frame_u8/<clip_id>_f<k>.u8`.

## Files

- `clips.tsv`: the 65 pinned clips, with path, LFS sha256, sidecar fields,
  first-frame offset, idx1 offset, frame chunk offsets and per-range SHA-256
  (all 130 pinned: 2 from the author-time one-clip probe, 128 from the first
  driver download's `inventory.tsv`; the two pre-pinned values matched).
- `discover.sh` + `scripts/discover.py`: author-time resolution of `clips.tsv`
  from the HF tree API (per subject folder), all 140 sidecars, and each 200x
  clip's header and idx1. They are not part of the acceptance path.
- `download.sh`: license check, then sidecar, header, idx1 and frame ranges.
  Every range must show `x-linked-etag` = the pinned LFS sha256,
  `x-linked-size` = 1179674112, and an exact `Content-Range`.
- `scripts/hsmv_avi.py`: the RIFF/AVI parser (`plan`), frame-range checks
  (`inventory`) and sample writer (`build`).
- `scripts/selftest.py`: synthetic AVI header/idx1 tests, positive and
  negative. Every script runs it first.
- `scripts/verify_frames.py`: an independent re-derivation (byte search plus
  fixed stride, cross-checked with idx1) and byte comparison of every sample.

## Notes

- The dataset card says "Clips were segmented into 30 second runs", and 900
  frames at 30 fps matches that. The scout card's "5 s clips" was a mistake.
- Every 200x clip has the identical layout: an empty `00dc` chunk at 4096,
  the first frame chunk at 4104, a fixed stride of 1,310,728 bytes, and idx1
  at 1,179,659,304 with 901 entries. 384 trailing bytes follow the RIFF end.
- avih `dwTotalFrames` is 901, because it counts the empty leading chunk.
