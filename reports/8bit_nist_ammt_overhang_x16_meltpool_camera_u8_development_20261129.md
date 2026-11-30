# NIST AMMT Overhang X16 coaxial melt-pool camera uint8: development

## Outcome

Accepted `nist_ammt_overhang_x16_meltpool_camera_u8`: raw 8-bit frames from the coaxial (through-the-scan-optics) melt-pool monitoring camera of the NIST Additive Manufacturing Metrology Testbed, recorded during the 250-layer laser powder-bed-fusion build "Overhang Part X16" (nickel superalloy 625).

No local or downstream family holds additive-manufacturing or process-monitoring imagery. Camera radiance frames exist as a modality, so the novelty is labelled `new_source`. The nearest family measured by zlsim is downstream `mnist_px_28x28` at 0.0747 (verdict OK).

## Source and rights

- Source: NIST Public Data Repository record mds2-2309, version 1.1.1 (Lane B, Yeung H 2020, DOI 10.18434/mds2-2309).
- Archives: ten `MPMcameraTIF_Lxxx-yyy.zip` files of 3.07-5.74 GB each, 40,822,863,354 bytes in total. Each holds 25 per-layer Deflate64 (method 9) members `MPMcamera_L####.tif`.
- Pinning: per-zip size and sha256 come from the RMM record. Every member's local-header offset, compressed and uncompressed sizes and CRC-32 are pinned in `sources.tsv`, which has 250 rows.
- License: NIST open license, https://www.nist.gov/open/license. The RMM record declares this license and `accessLevel = public`, and `download.sh` asserts both.
  - Works of NIST employees are not subject to US copyright (17 U.S.C. 105).
  - Abroad, NIST grants a "non-exclusive irrevocable and unconditional right to print, publish, prepare derivative works and distribute", royalty-free and worldwide.
  - Attribution is requested. The record is not Standard Reference Data.

## Shape and conversion

- **Natural record:** one 120x120 uint8 frame (14,400 values) of a per-layer big-endian ImageJ TIFF stack.
- **What is fetched:** the full zips are never downloaded. The recipe fetches:
  - the last 128 KiB of each zip, whose central directory must equal the pinned rows;
  - per member, a 2.25 MiB prefix from the local header onward, decoded by `scripts/deflate64.py`. This is a pure-stdlib inflate with a 64 KiB window, length code 285 = 3 + 16 extra bits, and distance codes 30/31.
- **TIFF parsing:** the first IFD must give 120x120 frames, 8 bits, 1 sample and no compression.
- **Partial-member check:** a partial member has no CRC. Instead, the TIFF header is tied to the central directory by the exact identity `uncompressed_size == strip0 + N*14400 + (N-1)*126`, which held on all 250 layers.
- **Frame extraction:** frame k is `decoded[strip0 + 14400k : +14400]`, written unchanged.
- **Selection:** per layer, stack indices k = 12, 37, ..., 987 (40 candidates, 2.5 ms apart). Frames with max < 20 are dropped as laser-off. Nothing else is filtered, and constant or duplicate frames are fatal.
- **Zero background:** 84% of pixels are zero, and this comes from the source.
  - The user notes say: "the image acquisition FPGA reads pixel data in 8-pixel groups. If every pixel is below a threshold value of 10, the entire 8-pixel group is set to zero."
  - This was confirmed on every sample (see Judge checks).

## Accepted output

- Layers: 250 of 250. Upstream stacks hold 49,256-101,855 frames each, 18,980,683 in total.
- Candidates: 10,000. Dropped as laser-off: 252 (0-6 per layer; kept per layer 34-40).
- Primary samples: 9,748.
- Primary values and bytes: 140,371,200 (14,400 per sample, all the same size).
- Value distribution: 0 = 84.12%, 1-9 = 6.82%, 10-254 = 8.61%, 255 = 0.448%. All 256 values occur.
- Download: 591,798,315 bytes (zip tails, 250 member prefixes of 2,359,296 bytes each, RMM record, user notes PDF).

## Judge checks

- **Gate:** `gate.py` PASS with 0 warnings. Primary values 140,371,200, median 14,400, width 8.
- **Verify:** I ran `bash verify.sh` myself. Result: VERIFY OK, 9,748 samples, 250 layers, 256 distinct values, `unzip_frames_checked=10000`. The self-test passed, including the synthetic Deflate64 stream and its unzip cross-check. `build.sh` and `verify.sh` read only `.data/downloads`, call no network, and run only the local `/usr/bin/unzip`.
- **Bytes:**
  - Rendered frames show a saturated melt-pool core with a smooth fall-off and a tail whose direction varies.
  - In 12 random frames: zero fraction 0.79-0.89, saturated fraction 0.14%-0.67%, 143-212 distinct values per frame.
  - FPGA check over all samples: of 17,546,400 aligned 8-pixel groups, 2,793,302 are not all zero, and none of those has a maximum below 10.
- **Near-duplicates:** measured as mean absolute pixel difference (MAD).
  - Consecutive kept frames in one layer: median MAD 2.5, with about 3% identical nonzero pixels.
  - Same frame index in adjacent layers: median MAD 1.2.
  - 44,850 random pairs: minimum 0.49, median 4.75, against a mean intensity of about 5.
  - Per-layer statistics are stable from layer 1 to 250.
- **Rights:** I opened the license page and the downloaded RMM record myself (license URL, `accessLevel` public, NIST authors). No credentials or personal data.
- **Novelty:** `novelty.py` (URL, terms, breadth keys) matched only this candidate. The downstream u8 listing and the accepted manifests contain no AM or melt-pool imagery.
- **Breadth:** zlsim OK, nearest downstream `mnist_px_28x28` at 0.0747. The fill warning (mode share 0.884) is explained by the documented source thresholding above.
- **Caveat:** each layer contributes only its first ~0.1 s of laser time, because Deflate64 streams cannot be read at random positions. Diversity comes from 250 layers, alternating scan patterns and part geometry. At 140 MB the family exceeds the ~100 MB downstream selection target.
