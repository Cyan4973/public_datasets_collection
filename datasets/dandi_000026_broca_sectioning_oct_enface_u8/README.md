# dandi_000026_broca_sectioning_oct_enface_u8

Native uint8 en-face planes from the single 8-bit serial-sectioning OCT
reflectivity volume in DANDI:000026, *Human brain cell census for BA 44/45*
(CC BY 4.0). The volume is a post-mortem human Broca's-area block, subject I46,
sample BrocaAreaS01, 12 um isotropic, 627 z-planes of 1230 x 1271 px. Each
sample is one complete TIFF page (one z-plane), written byte-for-byte as stored.

## Source

- Dandiset: https://dandiarchive.org/dandiset/000026/draft. The license
  `spdx:CC-BY-4.0` and access `dandi:OpenAccess` come from the API
  `https://api.dandiarchive.org/api/dandisets/000026/versions/draft/`.
  There is no published version, so the recipe pins the content-addressed
  asset instead:
  - id `b686f4c2-fee7-447c-b86e-35059795522c`
  - path `sub-I46/ses-OCT/micr/sub-I46_ses-OCT_sample-BrocaAreaS01_OCT.ome.tiff`
  - size 986,902,655
  - dandi:sha2-256 `c4ed7d05...e813a7`
  - dandi-etag `07ad1d5b5b1da2e64e34c6a3ae2c51ea-15`
- The BIDS sidecar (asset `61ea8f8f-...`, 168 bytes) gives
  `PixelSize [12,12,12]` and `BitDepth 8`.
- Of the 12 raw OCT OME-TIFFs in the dandiset, only sub-I46 is 8-bit. Ten are
  uint16 and one (sub-I56) is 32-bit. None of the others is used.

## Layout (verified on every block)

The file is a classic big-endian TIFF (`MM`, 42) written by OME Bio-Formats
6.7.0. IFD *z* sits at `8 + z*1573800` and has 16 entries:

- uncompressed, 8 bits per sample, 1 sample per pixel, unsigned,
  RowsPerStrip 1
- StripOffsets and StripByteCounts are 1271 LONGs each
- `StripOffsets[i] = 10478 + z*1573800 + 1230*i`, so the strips are
  contiguous, and every StripByteCount is 1230
- the next-IFD pointer is `8 + (z+1)*1573800`

So the byte range `[8 + z*1573800, 8 + (z+1)*1573800)` holds exactly IFD *z*,
its tag values and plane *z*. `download.sh` fetches only that range for each
selected plane. It also fetches the TIFF header and the 130,047-byte OME-XML at
the file tail. The OME-XML must say XYCZT, SizeX 1230, SizeY 1271, SizeZ 627,
Type uint8, with TiffData mapping FirstZ = IFD = z for every plane. Every range
goes through the DANDI API download URL with `curl -L`, so the presigned S3 URL
is never cached. Each response must carry `Content-Range .../986902655` and the
pinned ETag.

## Values

The published code uses only 46 levels: `min(255, floor(k*256/45))` for
k = 0..45, i.e. 0, 5, 11, 17, 22, 28, ..., 238, 244, 250, 255. The candidate
card said `floor(k*255/45)`. That formula is wrong for 15 of the 46 codes (for
example the data has 91, not 90), and the recipe pins the observed formula. 0 is
the background outside the tissue.

Author-time probe of four planes:

| z | mean | zero share | distinct codes |
|---|---|---|---|
| 0 | 104.8 | 36.6% | 46 |
| 280 | 57.6 | 43.8% | 46 |
| 556 | 9.3 | 77.2% | 45 |
| 560 | 6.1 | 81.5% | 43 |

These are stretched and quantized intensities, not raw detector counts.

## Selection and output

- Planes z = 0, 4, ..., 556, i.e. 140 samples. The deepest 67 planes (560-626)
  lie beyond the tissue and are excluded.
- Each sample is `samples/<id>/oct_enface_reflectivity_u8/oct_enface_z<zzz>.u8`:
  raw uint8, row-major [1271, 1230], 1,563,330 bytes.
- Total: 218,866,200 bytes.
- Download: 220,462,055 bytes (140 blocks of 1,573,800 bytes, plus the
  130,047-byte OME-XML tail and the 8-byte header), plus about 30 KB of JSON.
- `index/<id>/samples.jsonl` holds one row per plane: z_index, tiff_ifd,
  nominal depth, shape, statistics and SHA-256. No subject metadata is emitted.

## Checks

- **Shared rule (download, build, verify):** every pixel must be on the 46-code
  lattice. A plane with fewer than 32 distinct codes or less than 10% nonzero
  pixels is fatal.
- **Pins:** `plane_sha256.tsv` pins the SHA-256 of all 140 planes. Planes 0,
  280 and 556 were pinned at author time from independent probe fetches. The
  other 137 were filled in from `downloads/<id>/inventory.tsv` after the first
  full driver download, whose values for the three author pins matched.
- **Realized build:** plane means run from 9.29 to 108.34, the zero share from
  22.4% to 81.8%, and every plane has 44 to 46 distinct codes.
- **verify.sh:** decodes each plane again with an independent generic strip
  reader and byte-compares it with the sample. It recomputes every index
  statistic, checks the pins, looks for duplicates and stray files, and checks
  the manifest totals.
- **Self-test:** all three scripts first run a synthetic multi-page TIFF
  self-test (`scripts/selftest.py`).

## Caveats

- Diversity comes only from depth: one specimen and one volume.
- The dandiset is draft-only. The asset blob is content-addressed and pinned,
  but the draft metadata can change.
