# BOP HomebrewedDB PBR rendered depth uint16 development

## Outcome

Accepted `bop_hb_blenderproc_pbr_rendered_depth_u16`. It holds synthetic depth maps rendered by BlenderProc4BOP for the BOP Challenge HomebrewedDB (HB) `train_pbr` set.

It is the corpus's first rendered (z-buffer) depth family. The existing 16-bit depth families are real-sensor depth: `tum_rgbd_depth_u16` (Kinect v1 structured light) and `cvut_tless_kinect2_tof_depth_frames_u16` (Kinect v2 ToF). Rendered depth is noise-free and piecewise planar, has no sensor holes, and uses a 65535 far-clip saturation code. Strict v2 measures it as STRONG.

## Source and rights

- Source: Hugging Face `bop-benchmark/hb`, pinned revision `985ebaef7b1bd4bffb2039f18dd81faa647fd060`, file `hb_train_pbr.zip`.
  - 23,738,651,296 B, ZIP64, 2,082,301 entries.
  - LFS sha256 `f51a0479a341052af8db036cbba99842a5832762fd825db841a2ce0f821b29bd`.
- Access: anonymous HTTPS byte ranges for 450 members only (400 depth PNGs and 50 `scene_camera.json`), 131,284,111 B transferred. The zip itself is never downloaded.
- Integrity checks on every member range:
  - HTTP 206, with a Content-Range total equal to the pinned size;
  - X-Linked-ETag equal to the pinned LFS sha256;
  - local header name, method and sizes, and inflated CRC32/size against the pinned central-directory values in `scripts/members.tsv`.
- License: CC0 1.0 Universal.
  - The HB entry on the BOP datasets page reads "license: CC0 1.0 Universal" and lists "PBR-BlenderProc4BOP training images" (`hb_train_pbr.zip`) among its downloads.
  - The HF repo at the pinned revision declares `license: cc0-1.0` and is not gated.
  - The original HomebrewedDB LICENSE.html link has rotted (it now redirects to the TUM CAMP homepage). The two statements above, from the BOP team who produced and distribute the renders, cover the exact files.

## Shape and conversion

- Natural record: one rendered depth image, `train_pbr/<scene>/depth/<frame>.png`. Each is a 640x480, 16-bit grayscale, non-interlaced PNG, emitted as one raw little-endian uint16 sample (307,200 values).
- Selection: all 50 scenes, with frames 0, 125, ..., 875 of 0..999 in each. The selection is deterministic and ignores content, so frames with far clip are kept.
- Decode: strict pure-stdlib PNG decoding (chunk CRCs, contiguous IDAT, complete zlib stream, filters 0–4 with bpp 2), then a big-endian to little-endian swap. Every source row uses filter 0.
- No rescaling, clipping or remapping.
- Unit: 0.1 mm per code. All 50 `scene_camera.json` files are byte-identical, with `depth_scale` 0.1 for every frame and a single `cam_K`.
- 65535 is the encoder's saturation code (beyond 6.5535 m, or no surface), kept as stored.

## Accepted output

- Primary samples: 400 (50 scenes x 8 frames)
- Primary values: 122,880,000
- Primary bytes: 245,760,000
- Sample size: 307,200 values (614,400 B) for every sample; median 307,200
- Downloads stored on disk (inflated members): 138,964,841 B
- Series zero fraction: 0.0
- Series 65535 fraction: 0.052273. 65535 is also the mode. 58 of 400 frames contain far clip, with a maximum of 0.8027 in a single frame.
- Series distinct values: 64,350; per frame 2,257–55,528 (median 17,117)
- Inner value range: 1,186–65,534
- Aggregate decoded SHA-256 (sorted sample files, concatenated): `c9d2bc4dcd8f5655f76982b5c0b520bb6fc34693bdcdf841e5e1f61f1eb943df`
- Strict v2: STRONG.
  - best_bf 4.467, top operation `zl.delta_int`, production gap -0.57%.
  - Nearest neighbour `tr_train:power_global_active` at fdist 0.482.
  - No redundant, sibling, fill or interleave warnings.

## Judge checks

- `gate.py` passes with no warnings. I ran `verify.sh` myself and it succeeded: all 400 frames were re-decoded byte-identical, the statistics and gates were re-checked, and the manifest totals match.
- `build.sh` and `verify.sh` read only `.data/downloads`. Network access is confined to `download.sh` and `discover.sh`, and the scripts contain no credentials.
- I decoded 3 PNGs (scenes 3, 22, 44) with my own minimal `struct`/`zlib` decoder. The output is byte-identical to the stored samples, and the PNGs contain only IHDR, IDAT and IEND chunks.
- Value checks on 8 frames across scenes 0–49:
  - inner depth 0.18–4.75 m, medians 0.60–1.56 m;
  - horizontal and vertical delta medians are of similar size, so the orientation is correct;
  - 55–81% of second differences are within ±1, which fits quantized planar surfaces.
- Near-duplicates: none. Across all 1,400 within-scene frame pairs, the highest equal-pixel fraction (0.54) comes entirely from shared 65535 pixels. Outside those, only about 1e-5 of values match. All 400 SHA-256 hashes are unique.
- Novelty:
  - No term or host match locally, in the registry, the ledger or downstream. The only `bop-benchmark` mention is a license note in the T-LESS recipe, whose bytes come from ptak.felk.cvut.cz Kinect2 data.
  - `novelty.py --url` crashed on an unrelated malformed URL elsewhere in the corpus, so I grepped manifests for the source hosts manually.
  - fdist from the strict_v2 16-bit library (840 families): T-LESS ToF depth 0.85, TUM RGB-D depth 1.15, Polyhaven displacement 0.93, SRTM 0.63–0.87, eq_depth 0.69.
- `novelty_kind` is recorded as `new_source` rather than the card's `new_quantity`: depth at 0.1 mm/code already exists at u16, and what is new is the synthetic rendering process.
- Cosmetic: the README quotes 138,967,423 B for downloads on disk; the actual file total is 138,964,841 B, which is the figure in the manifest. This is not material.
