# iNaturalist CC0 photo JPEG luma DCT coefficient int16 development

## Outcome

Accepted `inat_open_data_cc0_photo_jpeg_luma_dct_coefficients_i16`. It holds the
complete quantized luma (Y) 8x8 DCT coefficient arrays of 96 CC0 iNaturalist
research-grade observation photos, written as native libjpeg `JCOEF` int16
little-endian, one photo per sample.

This is the first family in the corpus, locally or downstream, in the
coefficient domain of a lossy image codec. These are the integers a baseline
JPEG stores, and the domain that lossless JPEG recompressors (Lepton, packJPG,
JPEG XL transcoding) work on. Existing photographic families (`cifar10_pixels_u8`,
`met_open_access_paintings_u8`, `polyhaven_material_roughness_u8`) all hold
decoded pixels. Strict v2 measured the nearest family at fdist 0.819
(`noaa_isd_lite:isd_precip1h`), which gives a verdict of STRONG.

## Source and rights

- Source: AWS Open Data Registry bucket `s3://inaturalist-open-data`, objects
  `https://inaturalist-open-data.s3.amazonaws.com/photos/<photo_id>/original.jpg`
- Selection: iNaturalist API v1, used once by `discover.py` on 2026-12-20
- Source objects: 96, totalling 108,796,567 bytes (453,809 to 2,260,133 per
  photo); size and S3 ETag MD5 are pinned in `sources.tsv`, and SHA-256 is
  recorded in `download_plan.tsv`
- License: CC0 1.0, set per photo. The registry YAML says "Creative Commons or
  Public Domain (CC0), varying by image". The iNaturalist open-data README
  defines CC0 attribution as "[login], no rights reserved (CC0)". The recipe
  keeps only photos whose own photo-level `license_code` is `cc0`. Observer
  logins are kept in `sources.tsv` for courtesy attribution only.
- Safety: observations in genus Homo are skipped. EXIF is stripped upstream,
  and only luma coefficients enter the samples.

## Shape and conversion

Each natural record is one iNaturalist photo, `original.jpg`. Selection was
deterministic. For each of 24 creation dates (the 1st and 15th of every 2025
month), `discover.py` took the first 4 qualifying photos in ascending
observation id. A photo qualified if it met all of the following:

- photo-level license `cc0`
- not hidden or flagged
- extension `.jpg`, with API dimensions 1536x2048 or 2048x1536
- one photo per observation and per observer
- a 32 KiB header range GET showing SOF0 8-bit, Y2x2/Cb1x1/Cr1x1 sampling, and
  DQT0/DQT1 byte-identical to the libjpeg Annex K tables scaled to quality 95

Of 4,085 header-checked candidates, 2,343 were rejected for other DQT tables
and 1,646 for other chroma sampling.

`scripts/jpegcoef.py` is a pure-stdlib baseline decoder. It parses
DQT/DHT/SOF0/DRI/SOS, unstuffs `0xFF00`, decodes canonical Huffman symbols
(the DC category plus magnitude bits, and AC run/size with ZRL and EOB), and
re-accumulates DC from DPCM. It decodes every MCU, requires each interval to end
in all-ones padding followed by EOI, and keeps only the Y blocks. Each block's
64 coefficients are written in the zigzag order the file stores them. Blocks are
written in native MCU order: MCUs in raster order, and the four Y blocks of each
MCU as UL, UR, LL, LR. There is no dequantization, IDCT or color conversion.
int16 is libjpeg's native coefficient type: DC for this quantizer spans
-512..508 (about 10 bits), and AC reaches about ±866.

## Accepted output

- Primary series: `inat_q95_luma_dct_coefficients_i16` (int16, little-endian)
- Primary samples: 96 (81 portrait 1536x2048, 15 landscape 2048x1536)
- Values per sample: 3,145,728 (49,152 blocks x 64)
- Primary values: 301,989,888
- Primary bytes: 603,979,776
- Value range: -866 to 813; DC range -512 to 508
- Mean zero fraction: 0.5830 (per photo 0.167 to 0.821)
- Mean share outside int8: 1.41% (per photo 0.11% to 3.15%)
- Distinct values per photo: 648 to 1,430; all 96 sample SHA-256 values are
  unique
- Taxonomic spread (iconic taxa): Plantae 43, Insecta 23, Aves 10, Fungi 7,
  Arachnida 4, others 9
- Observers and observations: 96 distinct of each
- Strict v2: best_bf 6.97 (top op `zl.sparse_num`), gap_pct 0.62, nearest fdist
  0.819, verdict STRONG, with no redundant series, sibling clones, fill warnings
  or interleave warnings

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh`, which I ran myself: exit 0. The self-test passed 18 synthetic
  cases. The independent bit-serial T.81 F.2.2.3 decoder reproduced all 96
  samples byte-for-byte, and the index sha256/min/max and manifest totals
  matched.
- Local only: `build.sh` and `verify.sh` read only `.data/downloads`,
  `download_plan.tsv` and `sources.tsv`.
- Bytes: I read 6 samples with `array('h')`.
  - DC is bounded at exactly ±1024/DQT[0].
  - Positive and negative counts are symmetric.
  - The zero fraction rises with zigzag frequency.
  - No sample is degenerate, a duplicate, or a concatenation.
- External decoder cross-check (mine, on photos different from the builder's).
  - I dequantized the emitted coefficients of photos 513689612 and 473305687
    with the pinned DQT and ran a float IDCT.
  - I compared the result with ffmpeg's `yuvj420p` Y plane over the first 200,
    600 random and the last 200 MCUs: 512,000 pixels in all.
  - The maximum difference was 1 grey level and the mean 0.016 and 0.012. That
    confirms the values, the zigzag order, the within-MCU block order and sync
    to the end of the scan.
- Homogeneity: the marker layout is identical across all 96 files (no JFIF, two
  DQT segments, four DHT segments; ICC APP2 present in 91). The DQT pair,
  sampling and dimension class are enforced in code.
- Rights:
  - I fetched the registry YAML and the iNaturalist README myself.
  - An API spot check of 16 of the 96 observations found the photo-level
    `license_code` = `cc0` and research grade every time, with matching taxa.
  - No credentials appear in any script.
- Novelty: the stock `novelty.py` crashes on an unparsable corpus URL, so I ran
  it through a URL-tolerant wrapper in `/tmp`.
  - URL, term, `--type`, `--instrument` and `--archive` checks found no
    coefficient-domain family locally or downstream.
  - The only term hits were pixel-domain JPEG recipes and the "LDCT" substring.
- Non-blocking notes:
  - README says the download is "about 120 MB"; the exact figure is 108.8 MB.
  - The probe range quoted in the README (about -630..690) is narrower than the
    realized -866..813.
  - libjpeg's in-memory `JBLOCK` holds coefficients in natural order, while this
    recipe emits the file's zigzag order. The manifest states zigzag order
    explicitly, so the bytes are documented correctly.
