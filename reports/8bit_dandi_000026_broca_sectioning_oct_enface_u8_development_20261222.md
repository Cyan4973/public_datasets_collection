# DANDI:000026 serial-sectioning OCT en-face uint8: development report

## Outcome

Accepted `dandi_000026_broca_sectioning_oct_enface_u8`. It holds 140 native uint8 en-face planes of the only 8-bit serial-sectioning optical coherence tomography (OCT) reflectivity volume in DANDI:000026, *Human brain cell census for BA 44/45*. The volume is sub-I46, sample BrocaAreaS01, a post-mortem human Broca's-area block imaged at 12 µm isotropic.

This is the first OCT family of brain tissue, and the first en-face OCT family from serial sectioning, at any width. The only other OCT family is `mendeley_thorlabs_callisto_textile_oct_bscans_u8`: Thorlabs SD-OCT cross-sectional B-scans of fabrics, so a different instrument, specimen and orientation. The novelty is therefore new content in a known modality.

## Source and rights

- Dandiset: DANDI:000026, draft version only, no published version.
- Pinned asset (content-addressed):
  - id `b686f4c2-fee7-447c-b86e-35059795522c`
  - path `sub-I46/ses-OCT/micr/sub-I46_ses-OCT_sample-BrocaAreaS01_OCT.ome.tiff`
  - contentSize 986,902,655
  - dandi:sha2-256 `c4ed7d0537afc9af4b06d910b890ea47e407500c554799d1b27aa60d72e813a7`
  - dandi-etag `07ad1d5b5b1da2e64e34c6a3ae2c51ea-15`
- BIDS sidecar (asset `61ea8f8f-…`, sha256-pinned): PixelSize [12,12,12] and BitDepth 8.
- License: the dandiset metadata gives `"license": ["spdx:CC-BY-4.0"]` and access `dandi:OpenAccess`. The asset JSON also gives `dandi:OpenAccess`. download.sh re-checks both on every run.
- The tissue is de-identified post-mortem brain-bank material. Only pixel intensities are emitted, with no subject metadata.

## Shape and conversion

The file is a classic big-endian OME-TIFF written by Bio-Formats 6.7.0: 627 uncompressed uint8 pages of 1230x1271, one page per z-plane, RowsPerStrip 1. Page z sits in the byte block `[8 + z*1573800, 8 + (z+1)*1573800)`, which holds IFD z, its tag values and 1271 contiguous 1230-byte strips.

- **Download.** download.sh fetches only these blocks, plus the 8-byte header and the 130,047-byte OME-XML tail. Every response must carry the pinned etag and the exact Content-Range.
- **Validation.** Each IFD is fully walked: 16 pinned tags, strip contiguity, every StripByteCount, and the next-IFD pointer. The OME-XML must give SizeZ 627, Type uint8, XYCZT, and map plane z to IFD z for all 627 planes.
- **Conversion.** Each plane's strip bytes are written unchanged as one raw uint8 [1271, 1230] sample. There is no rescale, remap, crop or tiling.
- **Values.** Every pixel is on the producer's published 46-code lattice `min(255, floor(k*256/45))`, k = 0..45. A value off the lattice is fatal. 0 is background outside the tissue.
- **Selection.** Planes z = 0, 4, …, 556: the tissue-bearing range 0-559 at stride 4. The 67 deepest planes lie mostly beyond the tissue and are excluded.

## Accepted output

| Measure | Value |
|---|---|
| Primary series | `oct_enface_reflectivity_u8` (uint8) |
| Samples | 140 |
| Values and bytes per sample | 1,563,330 |
| Total values and bytes | 218,866,200 |
| Download | 220,517,049 bytes, including about 55 KB of JSON metadata |
| Plane mean | 9.29 to 108.34 |
| Zero share | 22.4% to 81.8%, median 46.5% |
| Distinct codes per plane | 44 to 46 |
| Pinned SHA-256 values | 140 of 140 (3 author-time pins cross-checked) |
| Duplicate planes | none |
| Strict v2 | STRONG; nearest `osf_pmdata_fitbit_versa2_minute_steps_u8` at fdist 0.4913, d_bf 0.286, c_top3 0.365; best_bf 3.12 (`zl.sparse_num`); gap_pct -0.63% |
| Strict v2 warnings | no redundant series, sibling clones, fill warnings or interleave warnings |

## Judge checks

**Mechanics and reproducibility**
- **Gate.** I re-ran `gate.py`: PASS with no warnings (values 218,866,200, median 1,563,330, widths [8]).
- **Verify.** I ran `verify.sh` myself: self-test, then container check, then independent strip-by-strip re-decode and byte-compare of all 140 samples. All 140 pins matched, as did the index statistics and manifest totals.
- **Local build.** `build.sh` reads only the cached downloads.
- **Download log.** 142 range fetches (140 planes, the header and the tail) and an inventory of 140 blocks totalling 220,332,000 bytes.

**Conversion spot-check**
- I parsed blocks z = 0, 212 and 556 with my own `struct` code: 16 entries, W 1230, H 1271, bps 8, compression 1, SampleFormat 1.
- The first strip sits at block offset 10470, and its strip bytes are identical to the sample files.

**Bytes**
- Across a 10-plane subset I found no value off the lattice, and zlib ratios of 2.6-3.2x.
- Montage thumbnails (z = 0, 140, 280, 420, 556) and a full-resolution crop show real cortex: gyral folds, grey/white contrast and vessel cross-sections, with embedding-medium texture in the background.
- Plane means follow a regular depth sawtooth: brightness decays within each physical section and resets at the next cut. This is genuine OCT attenuation within one process.
- Planes 4 apart are not near-duplicates: about 8% of jointly nonzero pixels are equal, with a mean absolute difference of 22-26 codes.

**Rights and safety**
- I read the fetched `dandiset_draft.json`: license `['spdx:CC-BY-4.0']`, access OpenAccess.
- The asset JSON for b686f4c2 gives OpenAccess, image/tiff, size 986,902,655.
- No credentials appear in any script, and the samples and index carry no subject metadata.

**Novelty**
- I grepped every `datasets/` and `staging/` recipe for dandiarchive, 000026 and the asset id. None uses dandiset 000026, and the registry and ledger have no prior row.
- I did this by hand because `novelty.py --url` crashes with "Invalid IPv6 URL" while parsing a malformed URL in another recipe. That is a tooling bug, unrelated to this candidate.
- The type, instrument and archive queries return 0 members each.
- In the vocabulary, the only OCT entry is `oct_bscan_image` (the textile B-scans).

**Homogeneity and volume**
- One volume, one specimen, one lattice and one geometry. The uint16 and 32-bit volumes are never fetched.
- 219 MB kept from about 220 MB downloaded out of a 987 MB file.
- Diversity is depth-only, which the README and manifest state openly. That is acceptable for a single homogeneous volume of this size.
