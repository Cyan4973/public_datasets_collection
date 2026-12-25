# EarthStat / Monfreda 2008 per-crop yield rasters (t/ha), harvested cells, float32

Crop yield in tonnes per hectare, circa 2000 (1997-2003 average), from the
EarthStat "Harvested Area and Yield for 175 Crops" product (Monfreda,
Ramankutty & Foley 2008, *Global Biogeochemical Cycles* 22, GB1022). The
yields come from agricultural census and survey statistics for the smallest
political unit available (FAO national data, Agro-MAPS, and national censuses
at state or county level). Each unit's yield is applied to every harvested
5-arc-minute cell in that unit, with gap-filling from neighbouring units.

- **Source**: `Monfreda_YieldPerHectare.zip` (20,209,410 bytes) on the UC
  Davis geodata mirror, `https://geodata.ucdavis.edu/geodata/crops/monfreda/`.
  The original EarthStat S3 bucket now answers `NoSuchBucket`. The mirror's
  `prep.R` shows that the zip is only a `zip -jX` repack of the original
  EarthStat GeoTIFFs plus the METADATA pdf.
- **License**: CC BY 4.0. The EarthStat dataset page says "License: Creative
  Commons Attribution 4.0 International" and links to the CC BY 4.0 deed.
  Cite Monfreda et al. 2008 (doi:10.1029/2007GB002947) and EarthStat.

## Natural record and sample

One crop's `<crop>_YieldPerHectare.tif` is one sample. Each TIFF is a
4320x2160 float32 raster (BitsPerSample 32, SampleFormat 3), PackBits
compressed (32773) and tiled 432x224 (10x10 tiles). Row 0 is 90N and column 0
is 180W. The last tile row is padded to 2240 rows, and the padded rows are
dropped. The value 0 means the crop is not harvested in that cell. A sample
holds only the harvested cells (value > 0 and finite), in raster row-major
order (north to south, west to east), as the original little-endian float32
bytes. The stream is therefore piecewise constant along administrative units.

## Crop selection (content-blind)

The rule keeps every `*_YieldPerHectare.tif` member whose **compressed size in
the zip is at least 100,000 bytes**, in central-directory (alphabetical)
order. It selects 80 of the 172 crops. The crops below that size are tiny,
near-constant rasters: carrotfor has 7,264 cells, 2 distinct values and a 97%
modal share, and pyrethrum and abaca have 5 distinct values each. The pinned
list is in `crops.tsv` (member, compressed and uncompressed size, CRC-32,
offset). `discover.sh` re-derives it from the live central directory.

Crops kept (80): alfalfa, apple, apricot, avocado, banana, barley, bean,
broadbean, buckwheat, cabbage, carrot, cassava, castor, cauliflower, cherry,
chickpea, chilleetc, citrusnes, coconut, coffee, cotton, cucumberetc,
eggplant, fruitnes, garlic, grape, grapefruitetc, greenbean, greenbroadbean,
greencorn, greenpea, groundnut, legumenes, lemonlime, lentil, lettuce,
linseed, maize, maizefor, mango, melonetc, millet, mixedgrass, nutnes, oats,
onion, orange, papaya, pea, peachetc, pear, pimento, pineapple, plum, potato,
pulsenes, pumpkinetc, quince, rapeseed, rice, rubber, rye, safflower, sesame,
sorghum, soybean, strawberry, sugarbeet, sugarcane, sunflower, sweetpotato,
tangetc, tea, tobacco, tomato, tropicalnes, vegetablenes, walnut, watermelon,
wheat.

## Missing values and artifacts

- 0.0 (not harvested) is dropped, so no sentinel is kept. Zero, -0.0,
  negative and non-finite cells would also be dropped and counted in
  `filtered/<id>/build_stats.json`. The probes found none of them.
- Tiny positive artifacts (about 1e-22 to 1e-19) are kept exactly as
  published, because they are positive, finite source values and the rule
  does not alter source content. In the realized build, 236,110 of the
  37,824,382 kept cells (0.62%) are below 1e-3, in seven crops: legumenes
  159,115 of 210,155 cells (76%; 2,406 distinct tiny values), rubber 48,267,
  buckwheat 14,547, walnut 6,183, coconut 3,141, sugarbeet 2,924 and tea
  1,933. They look like yields scaled down by about 1e-20 in the source (for
  example 8.1888885e-21 = 73.7/9 x 1e-21). For most of its cells, legumenes is
  therefore a source-artifact regime rather than a plausible yield.
- Build and verify share the same degeneracy bounds: at least 1,000 kept
  cells, at least 16 distinct values, a modal share below 0.80, and min > 0.
  In the realized build the highest modal share is rubber at 0.356, followed by
  safflower (0.312), greenbroadbean (0.306, only 736 distinct values) and
  coconut (0.301). The smallest crop is legumenes with 210,155 cells and the
  largest is vegetablenes with 899,686.

## Realized output (build 2026-12-24)

80 samples, 37,824,382 float32 values, 151,297,528 bytes. The median crop has
about 456,657 cells. The zip's full-file sha256
(195b750384050b2bdd8579f9e3f86ca0ed341f357ff786c9650fcc92ba54a3e8) is pinned
in `download.sh` and `manifest.toml`. Build takes about 19 s and verify about
28 s in pure Python.

## Probe statistics (members range-fetched 2026-12-24)

| crop | kept cells | distinct | modal share | runs | min | max |
|---|---|---|---|---|---|---|
| maize | 824,433 | 16,039 | 0.075 | 118,469 | 0.0267 | 22.67 |
| greenbroadbean | 319,769 | 736 | 0.306 | 6,234 | 0.63 | 24.97 |
| alfalfa | 280,682 | 2,323 | 0.077 | 23,196 | 3.02 | 79.93 |
| sugarbeet | 245,444 | 2,391 | 0.051 | 16,948 | 8.9e-20 | 89.27 |

## Scripts

- `download.sh`: curl, resumable, with stall limits, for the single zip. It
  rejects the payload unless the size, the central directory (sha256 pinned,
  173 entries), the crop table, every selected member's CRC-32 and every
  TIFF header match, and the full-file sha256 matches the pinned value. It
  writes `download_receipt.tsv`.
- `build.sh`: runs `scripts/monfreda.py build`, with a hand-rolled ZIP
  reader, the PackBits decoder (bytes multiplication for repeat runs) and
  zero-run skipping. It writes `samples/<id>/yield_t_ha_f32/<crop>.bin`,
  `index/<id>/samples.jsonl` (with crop, min/max from the stored float32,
  distinct count, modal share and sha256) and `build_stats.json`.
- `verify.sh`: runs `scripts/verify_samples.py`, which is independent of the
  build code. It uses the stdlib `zipfile` reader, separate TIFF and PackBits
  code and a whole-raster array filter, then byte-compares every sample and
  re-checks the crop rule, index fields, min/max, bounds and manifest totals.
- Both decoders self-test on synthetic tiled TIFFs. The tests cover clipped
  last tile rows and columns, literal runs, repeat runs, the -128 no-op,
  zero, -0.0, NaN, inf, negative values and tiny positive values.

Not included: the HarvestedArea, Production and DataQuality products. They are
different quantities and much larger downloads (about 225 MB each).
