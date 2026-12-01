# Thorlabs Callisto SD-OCT B-scans of textile fabrics (Mendeley kddwp4k7ff v1), uint8

Source: Mendeley Data `kddwp4k7ff` version 1, "Optical coherence tomography
image dataset of textile fabrics" (Metin Sabuncu, Hakan Ozdemir; Dokuz Eylul
Universitesi; published 2021-10-22; doi:10.17632/kddwp4k7ff.1). The license is CC BY 4.0.
The data article is Sabuncu & Ozdemir, *Data in Brief* (2022), PMC9679701,
also CC BY 4.0.

## What is collected

**All 1,476 OCT B-scans** in the single deposit file `FabricOCTData.zip`
(347,783,181 bytes). Each B-scan is a 512 x 512 cross-section (2 mm lateral
scan x 1.7 mm depth) of a fabric surface at a random location. Each becomes
one raw `uint8` sample of 262,144 values, written row-major: depth rows top
(shallow, air) to bottom, lateral columns left to right. The output is 1,476
samples and 386,924,544 bytes.

| fabric | B-scans | fabric | B-scans | fabric | B-scans |
|---|---|---|---|---|---|
| Cotton1 | 195 | Polyester1 | 160 | Wool1 | 173 |
| Cotton2 | 140 | Polyester2 | 168 | Wool2 | 180 |
| Cotton3 | 160 | Polyester3 | 120 | Wool3 | 180 |

All scans come from one instrument: a Thorlabs CAL110C1 Callisto
spectral-domain OCT with a 930 nm source, exported by ThorImage OCT. There was
one operator and one session (every file name carries `_07172020`), and the
scan geometry was fixed. The 9 fabrics are pure cotton, wool or polyester,
three fabrics per fibre. Every image shows the same regime: zero (air) above
the surface, then a speckled scattering band from the yarns/fibres that
attenuates with depth.

## What a value means

Each value is the vendor's 8-bit OCT display intensity. ThorImage maps the
depth-resolved backscatter reflectivity to gray: the mapping is
log-compressed, and anything below the noise floor is clipped to 0. The
authors state the images are "raw OCT-B files saved through the ThorImage
software package" and that "no extra image processing or filtering was
performed". This is therefore a display export, not linear interferometric
data, and no per-pixel calibration beyond the 2 mm x 1.7 mm field is
published.

**Zero share.** Zero (sub-floor) is the modal value of every B-scan and
covers 27.4-58.3 % of its pixels (median 42.1 % over all 1,476 built
samples; Wool frames run highest). The exact per-sample
`zero_fraction` / `modal_fraction` is in `samples.jsonl`, and the range is in
`filtered/<id>/ingest_stats.json`. This is genuine clipped intensity, not
fill. Only the top few rows (air above the fabric) are entirely zero; the
other zeros are spread through the image, in gaps between fibres, under
strongly scattering yarns and at depth. Build and verify fail if any frame's
modal value exceeds 75 % or a frame has fewer than 64 distinct values.

## Decode path

1. `download.sh` refetches the Mendeley API dataset record and fails unless
   it still says id `kddwp4k7ff`, version 1, the DOI, and CC BY 4.0. It
   checks that the root listing holds exactly `FabricOCTData.zip` with the
   pinned file id, size and sha256. It then downloads the zip with resumable
   curl (`-C -`, stall detection, no `--max-time`) into a `.part` file,
   enforces size and sha256, and checks that the zip's PNG members (name,
   size, CRC-32) equal `scripts/members.tsv`. Every 150th member's IHDR must
   be 512x512 8-bit RGB.
2. `build.sh` runs `scripts/selftest.py`, then `scripts/oct_build.py`. That
   script opens the zip with `zipfile` and skips the 13 directory entries,
   4 `.DS_Store` files and 11 `__MACOSX` entries; nothing else may be
   present. It decodes each PNG with decoder A (`scripts/oct_png.py`):
   - strict chunk walk with CRCs;
   - IHDR must be 512x512, bit depth 8, colour type 2, not interlaced;
   - inflate the concatenated IDAT with an exact length;
   - undo filters 0-4 with bpp 3;
   - prove **R == G == B on every pixel**, then keep R.

   RGB triplets are never emitted. Duplicate pixel payloads are fatal.
3. `verify.sh` runs the self-test, then `scripts/oct_verify.py`:
   - It reads the zip with its own central-directory walker and raw inflate.
   - It decodes with an independently written decoder B. B proves the filtered
     scanline bytes are channel-identical per pixel, which is equivalent to
     R == G == B for bpp-3 filters, and then unfilters one channel with bpp 1.
   - It byte-compares every sample and recomputes every index field and
     statistic.
   - It checks the sample directory against the index, the manifest counts,
     and the aggregate SHA-256.

The self-test round-trips synthetic 512x512 gray-in-RGB PNGs. It covers each
filter type 0-4, random per-row filters and cycling filters, split IDAT, and
sRGB/gAMA/pHYs chunks, all through both decoders. It also checks 15
malformed or out-of-policy rejections, and round-trips a synthetic zip
through the verifier's zip reader. All the probed source PNGs use filter type
0 on every row and carry sRGB, gAMA and pHYs ancillary chunks.

## Novelty and caveats

- `novelty.py --vocabulary` finds no OCT measurement type at any width in the
  corpus, and no recipe, registry or downstream entry for this deposit.
- **Prior rejection to keep in mind:** `figshare_macular_hole_sdoct_bscans_u8`
  (8-bit display-gray retinal SD-OCT) was rejected as WEAK against
  downstream `cov_hillshade` (distance 0.0457), and for its LGPL-3.0 Kaggle
  origin. The scout's read-only zlsim pre-check on 9 decoded B-scans from
  this deposit puts the nearest family at 0.0746 (MOLA AEDR shot energy) and
  `cov_hillshade` at 0.148, against a redundancy threshold of 0.05. The
  expected verdict is OK, not STRONG. The authoritative number is the
  post-build `zlsim.py gate`.
- Not included: the same contributor's leather OCT deposit (`bx2xwd9gsh`) and
  retinal OCT sets. They are different materials or instruments and would be
  separate families.
- Scans within a fabric were taken about 2 s apart at different surface
  locations. They look alike by design (same material), but they are not
  copies: build and verify reject identical pixel payloads.

## Attribution

M. Sabuncu and H. Ozdemir, *Optical coherence tomography image dataset of
textile fabrics*, Mendeley Data, V1, 2021, doi:10.17632/kddwp4k7ff.1, CC BY
4.0 (<https://creativecommons.org/licenses/by/4.0/>). Change made: the PNGs
were decoded to raw single-channel `uint8` arrays, dropping the identical G and B
channels.
