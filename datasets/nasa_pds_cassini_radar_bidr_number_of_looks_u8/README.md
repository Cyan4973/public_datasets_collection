# Cassini RADAR Titan SAR BIDR Number-of-Looks Image (BILQH, 128 pix/deg) UInt8

This recipe collects 32 complete Cassini RADAR synthetic-aperture-radar (SAR)
**number-of-looks** images of Titan from the NASA PDS BIDR archive
(`CO-SSA-RADAR-5-BIDR-V1.0`). Each sample is one product's native uint8
raster. Each pixel holds the number of SAR looks that the JPL BIDR processor
averaged to form the backscatter value of the same pixel in the sibling sigma0
product. The grid is 128 pixels/degree (about 351 m/pixel) in an oblique
cylindrical projection.

The label states: *"The data values in this file are the number of looks used
to produce the backscatter values for each pixel."*

- Series: `cassini_radar_bidr_number_of_looks_u8`. Primary, `uint8`, one sample
  per product, shape `LINES x LINE_SAMPLES`, line-major.
- Scope: every 5th product of the 159 Titan `BILQH` products, which gives 32
  SAR imaging segments from 28 flybys, Ta (T00A, 2004-10-26) through T126
  (2017-04-22). The total is 591,347,712 pixels from 10,660,556 ZIP bytes.
- Sample sizes range from 0.69 M pixels (T065 S03, 768x896) to 91.9 M pixels
  (T039 S06, 11392x8064). The median is 7.9 M pixels.

## Source

The USGS Astrogeology PDS Cassini bucket is anonymous S3:
`https://asc-pds-cassini.s3.us-west-2.amazonaws.com/RADAR/CORADR_vvvv/DATA/BIDR/<product>.ZIP`.
Each ZIP holds one DEFLATE member, `<product>.IMG`. That member is a PDS3
fixed-length file with an attached label, followed by the IMAGE object. The
ZIPs are 1–4% of the IMG size, so the recipe downloads the ZIPs, not the IMGs.

`sources.tsv` pins the following for each product:

- the population ordinal (see Selection)
- the volume
- the ZIP size and MD5 (the S3 ETag; all objects are single-part)
- the ZIP member CRC32 and compressed size
- the `.IMG` size and MD5 (the S3 ETag of the sibling uncompressed object)
- `RECORD_BYTES`, `FILE_RECORDS`, `LABEL_RECORDS`, `^IMAGE`, `LINES`,
  `LINE_SAMPLES`, the label `CHECKSUM`, and the start and stop times

`discover.sh` produced it on 2026-12-22. It is metadata only: one S3
`list-type=2` query per CORADR volume (prefix `DATA/BIDR/BILQH`), the ~5 KB
detached labels, and the 1 KB ZIP tails.

### Selection

In the product name, `B` is BIDR, `L` is the number-of-looks backplane, `Q` is
oblique cylindrical, and `H` is 128 pixels/degree. The 234 CORADR volumes hold
160 `BILQH` products: 159 of Titan and one of Enceladus
(`BILQH69S301_D232_E016S01_V02`, excluded). Product versions are 138 `V03` and
22 `V02`. No (flyby, segment) pair appears in both versions. The rule still
keys products by (flyby, segment) and keeps the highest version, so the recipe
can never emit both.

The full Titan H set is 3.68 GB of pixels, which is over the 1 GB cap. The
recipe therefore uses one fixed, content-blind rule:

1. Sort the 159 Titan products by (flyby in chronological order with T00A
   first, segment number) and number them 1..159.
2. Keep population ordinals 1, 6, 11, …, 156 (every 5th, starting with
   T00A S01).

The result is 32 products: 28 `V03` and 4 `V02` (T108–T126). `bidr.read_plan`
re-asserts the ordinal pattern. The rule takes small, high-altitude segments
as well as main S01 swaths (8 of the 32 are S01). This is intended: those
segments are part of the same population, not cherry-picked.

Every pinned label (detached and attached) asserts the same family constants:

- `DATA_SET_ID = CO-SSA-RADAR-5-BIDR-V1.0`, `TARGET_NAME = TITAN`
- `PRODUCER_INSTITUTION_NAME = "JET PROPULSION LABORATORY"`
- `SAMPLE_TYPE = "UNSIGNED INTEGER"`, `SAMPLE_BITS = 8`
- `SCALING_FACTOR = 1.00000000`, `OFFSET = 0.00000000`
- `MISSING_CONSTANT = "0"`
- the `NOTE` quoted above
- `MAP_PROJECTION_TYPE = "OBLIQUE CYLINDRICAL"`,
  `MAP_RESOLUTION = 128.0 <pix/deg>`

Excluded:
- the other BIDR kinds: BIB byte sigma0 (already collected by
  `nasa_pds_cassini_radar_bidr_sigma0_u8`), the float sigma0/incidence/
  latitude/longitude planes, and the BIM beam mask
- the 256 pix/deg `BILQI` products and the other resolutions
- `RADAR/superseded/`

## Conversion

1. `download.sh` fetches the ZIPs with resumable `curl -C -`, using
   `--speed-limit/--speed-time` rather than `--max-time`, and checks the size
   and MD5. It then runs `scripts/recipe.py validate`, which checks:
   - the ZIP holds exactly one unencrypted DEFLATE member named
     `<product>.IMG`, with the pinned sizes and CRC32
   - the MD5 of the inflated IMG equals the pinned `.IMG` ETag
   - the attached label agrees with the pinned geometry and the family
     constants
   - `RECORD_BYTES*FILE_RECORDS` equals the IMG size
   - `^IMAGE = LABEL_RECORDS + 1`
   - `FILE_RECORDS = LABEL_RECORDS + ceil(LINES*LINE_SAMPLES/RECORD_BYTES)`
   - a populated label `CHECKSUM` equals the sum of the image bytes
     (mod 2^32)
   - the image is not constant and not all-missing
2. `build.sh` inflates each ZIP and skips `(^IMAGE-1)*RECORD_BYTES` label
   bytes. `RECORD_BYTES` varies from 896 to 8064 and `LABEL_RECORDS` from 1 to
   5 across products; one image line fills one record. It then copies
   `LINES*LINE_SAMPLES` bytes unchanged. No scaling, remapping, cropping,
   tiling or concatenation is applied. Output:
   `samples/<id>/cassini_radar_bidr_number_of_looks_u8/NN_<product>.u8`, plus
   `index/<id>/samples.jsonl` with the shape, product, flyby, segment,
   population ordinal, times, SHA-256 and look-count statistics (mode, share
   of multiples of 4, count of 255).
3. `verify.sh` independently re-derives every sample. It parses the ZIP local
   header by hand (signature, then name length and extra-field length; no
   hardcoded 30-byte offset) and inflates with raw zlib (`wbits=-15`),
   requiring the DEFLATE stream to end exactly at the member boundary. It
   checks the CRC32 and IMG MD5, reads the label with separate regexes,
   recomputes the checksum, and byte-compares the result with the emitted
   sample. It also checks the index and the manifest totals.

### Label CHECKSUM

7 of the 32 labels carry `CHECKSUM = 000000000` even though their images are
not all zero. For example, T091 S07 sums to 37,970. JPL left the field
unpopulated on those labels. A non-zero `CHECKSUM` is enforced. A zero one is
recorded as `label_checksum_populated = false` in the index. Those products
are still covered by the pinned whole-IMG MD5 and the ZIP CRC32. On the probe
of T00A S01, the populated `CHECKSUM` (200,390,837) matched the pixel sum
exactly.

## Values and missing data

The physical value is the look count itself (`SCALING_FACTOR` 1,
`OFFSET` 0).

- Counts concentrate on multiples of 4. In T00A, 8, 16 and 12 dominate, and
  85% of non-missing pixels in the two-product probe are multiples of 4.
  Swath edges ramp through odd counts.
- High-look early segments reach 255, the largest uint8 count. T00A has
  39,376 pixels at 255 against a few hundred at each of 250–254, which
  suggests clipping at the type maximum. They are kept as stored.
- Small high-altitude segments hold only 1–4 looks (T091 S07).

**0 is the label `MISSING_CONSTANT`**: pixels of the projected rectangular
frame that lie outside the SAR swath. These pixels are **preserved in place**.
Swaths are long, narrow strips inside an oblique cylindrical rectangle, so
fill is a large share of every image. In the realized build, fill is 87.4% of
all 591,347,712 pixels (about 74.4 M non-missing look counts). Per product it
ranges from 64.6% (T061 S01) to 99.3% (T113 S05). The 8 S01 (main-swath)
segments sit at 64.6–79.7%. Small or oblique secondary segments, and large frames
around a thin strip (T029 S04, T043 S07, T113 S05, T120 S04), sit at 93–99%.
In 22 of the 32 products, 0 makes up 80% or more of the pixels. This is
expected: the raster is the natural record, so the recipe does not crop it to
the swath. Fill is real source structure. The accepted sigma0 recipe shares it,
at 70.3% fill. Per product, the number of distinct non-missing counts ranges
from 4 to 255 and the maximum look count from 4 to 255 (see
`.data/logs/<id>/build.latest.log`).

`verify.sh` rejects a product in any of these cases:
- it is constant or entirely missing
- it has fewer than 0.1% or fewer than 10,000 non-missing pixels
- it has fewer than 2 distinct non-missing look counts

## License

The data are NASA SMD mission data openly released through the NASA
Planetary Data System. The NASA SMD Scientific Information Policy
(https://science.nasa.gov/researchers/science-data/science-information-policy/)
states: "It is Science Mission Directorate (SMD) policy, consistent with NASA
and Federal policies, that information produced from SMD-funded scientific
research activities be made publicly available."

The labels name the Jet Propulsion Laboratory as producer, so unlike the
USGS-made BIB sigma0 files, the USGS public-domain statement does not apply.
The accepted Cassini recipes (`nasa_pds_cassini_vims_qube_i16`,
`nasa_pds_cassini_radar_bidr_sigma0_u8`) rely on the same NASA SMD and PDS
basis. Cite the Cassini RADAR Team (JPL), the data set ID and the product IDs.

## Novelty and caveats

- **Quantity:** this is a new quantity from a known archive. The only other
  Cassini BIDR recipe, `nasa_pds_cassini_radar_bidr_sigma0_u8`, takes the
  USGS BIB byte sigma0 dB files of T00A–T19, and its README explicitly
  excludes the L backplane. This recipe uses a different PDS product file
  with a different physical quantity, so no source file is shared. Five of
  the 32 segments (those in T00A–T019) are the same imaging segments as
  products in the sigma0 recipe, on the same grid. Their swath footprints (the 0 fill)
  therefore coincide.
- **Nearest material:** the nearest analogue is the per-pixel processing count
  map `nasa_pds_lro_lola_gdr_polar_shot_count_u8`. That map holds noisy shot
  counts on a polar grid. The look map is plateau-structured, with a
  multiples-of-4 lattice and graded swath-edge ramps.
- **Strict v2 risk:** the material is very low-entropy (ZIP/IMG about 1.8%)
  and zero-background, so it may sit close to label or mask rasters (for
  example `tcia_saros_ct_body_region_labels_u8` or
  `nasa_pds_lroc_nac_dtm_socet_confidence_codes_u8`). If the gate returns
  WEAK, that is the outcome to record. The selection should not be re-tuned
  to escape it.
- **Not a mask:** the values are counts with magnitude meaning. More looks
  mean less speckle variance in the sigma0 pixel. The values are not flags or
  categories.
- **Version mix:** the T108–T126 products are `V02` (the latest the archive
  holds for those segments). The family constants and NOTE are identical.
