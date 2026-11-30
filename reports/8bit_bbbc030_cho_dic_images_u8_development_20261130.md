# BBBC030 CHO DIC microscopy uint8 development

## Outcome

Accepted `bbbc030_cho_dic_images_u8` from the Broad Bioimage Benchmark Collection set BBBC030v1.

This is the corpus's first transmitted-light microscopy family. It holds differential interference contrast (DIC, Nomarski) images of unstained Chinese Hamster Ovary cells. The accepted BBBC families record fluorescence emission:

- `bbbc007_fluorescence_u8`
- `bbbc021_microscopy_tiff_u16`
- `bbbc039_microscopy_tiff_u16`

`bbbc038_nuclei_masks_u8` holds segmentation masks. DIC intensity instead encodes the gradient of optical path length along the shear axis: cells appear as relief-like bright and dark edges on a flat mid-gray background. Novelty is labelled `new_quantity`, because cell microscopy from the same archive already exists. The measured zlsim nearest family is the RIEGL lidar waveform u8 at distance 0.0707 (verdict OK), not BBBC007.

## Source and rights

- Landing page: https://bbbc.broadinstitute.org/BBBC030
- Archive: https://data.broadinstitute.org/bbbc/BBBC030/images.zip
  - 51,142,753 bytes, Last-Modified 2016-01-06
  - SHA-256 `a6c3e4e5b22e959aef2d003d4b2112e18cdc45116af9ec49dd827b26d7c3df0c`
  - Central-directory SHA-256 `48416c52e0b9dad7562c3939ec35195e024a867e617afb35210e8b4cc1895de2`
- License: CC BY 3.0 Unported. The landing page states: "The BBBC030v1 image set are licensed under a Creative Commons Attribution 3.0 Unported License by Peter Horvath and Krisztián Koós." download.sh, build.sh and verify.sh all check for this sentence.
- Citations: Koos et al. 2016, *Scientific Reports* 6; Ljosa, Sokolnicki & Carpenter 2012, *Nature Methods* 9:637.
- `ground_truth.zip` (hand-segmented contours) is not downloaded.

## Shape and conversion

Each natural record is one DIC field-of-view image, `images/choNN.png`, 1376x1032 pixels.

- **PNG format.** The published PNGs are 8-bit RGB (colour type 2) with the gray value triplicated. A strict pure-stdlib decoder validates the signature, chunk CRCs and chunk order. It inflates the image data to exactly 1032 x (1376 x 3 + 1) bytes and undoes scanline filters 0-4.
- **Single plane.** The decoder asserts R==G==B at every pixel and writes the G plane row-major, top row first. This is a lossless de-duplication of identical channels; no value is changed.
- **Excluded members.** The 62 `__MACOSX` AppleDouble entries are skipped, and any other unexpected member is fatal.
- **Source rendering.** The PNGs are the publisher's 8-bit export: MATLAB-style empty tEXt fields, every tIME 2015-07-02, one identical chunk pattern across all 60 files. Each image was contrast-stretched to 0..254 with a 0.01% saturated top tail, so value 254 occurs 140-145 times in every image and 255 never occurs. The histograms are gap-free.

## Accepted output

- Source images validated: 60 (cho01..cho60); skipped: 0
- Primary samples: 60
- Primary values: 85,201,920 (85,201,920 bytes, uint8)
- Sample size: 1,420,032 values each (shape [1032, 1376]); minimum, median and maximum are identical
- Value range: 0..254 in every image, with 254-255 distinct values
- Modal value: 76-110 per image, covering 11.1-16.1% of pixels
- Zero fraction: at most 0.023%; value 255 is absent
- Order-0 entropy: about 3.7 bits
- Aggregate sample SHA-256: `9da8201a233e691f7f544ac4e71785f5d365a646b3ae14cafd79db69cc9a287a`

The local build and the independent byte-for-byte verification both completed against the pinned archive.

## Judge checks

- **Gate.** `gate.py` passes with no warnings: values=85,201,920, samples=60, median=1,420,032, widths=[8].
- **verify.sh.** I re-ran it (about 100 s). The self-test (291 round-trips, 9 rejections) and the licence check passed. The independent hand-parsed ZIP and PNG re-derivation matched all 60 samples byte for byte, and the pinned aggregate digest matched. build.sh contains no network calls.
- **Licence.** I fetched the landing page myself and confirmed that the CC BY 3.0 sentence covers the BBBC030v1 image set and that `images.zip` is the listed download.
- **Bytes.** I used stdlib Python under `/tmp/autocollect/bbbc030_cho_dic_images_u8/`:
  - Histograms have no comb gaps.
  - Percentiles fit a mid-gray DIC background with long edge tails.
  - The 254- and 0-valued pixels lie in scattered clusters at cell edges, not in a burned-in overlay.
  - Pairwise correlation between images is about 0.09 (maximum 0.23 over all 1,770 pairs), so the images are distinct fields, not time-lapse duplicates.
  - Even and odd pixel pairs have the same neighbour-equality rate, so there is no upsampling.
  - Mean |dx| is flat across x mod 8 and y mod 8, so there are no JPEG block artifacts.
- **Novelty.**
  - `novelty.py --url`: only this staging recipe matches the exact path.
  - Term searches (differential interference contrast, Nomarski, brightfield, phase contrast, transmitted light) find nothing in datasets, the registry or downstream.
  - `--type/--instrument/--archive`: 0/0/0.
  - Downstream `transformer/source_data/u8` has no microscopy families.
- **Homogeneity.** One specimen, one microscope and lens, one geometry, one export date and chunk pattern, and an identical top-tail clip count in all 60 images.
- **Volume.** This is the whole published population of 60 images (85.2 MB from a 51.1 MB download).
- **Cosmetic, not blocking.** The card's figure of 1,419,912 values per image is wrong; the recipe correctly uses 1,420,032. The manifest's "0-255 range" wording describes the type range; the realised maximum is 254.
