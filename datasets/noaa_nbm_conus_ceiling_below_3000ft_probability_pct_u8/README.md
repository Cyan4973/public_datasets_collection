# NOAA NBM v4.2 CONUS probability of cloud ceiling below 914.5 m (3,000 ft), integer percent, uint8

Fifty-two complete fields of the **calibrated probability that the cloud ceiling is below
914.5 m AGL (3,000 ft)**, the aviation MVFR ceiling boundary. They come from the NOAA/NWS/MDL
National Blend of Models (NBM), CONUS 2.5 km grid (2345 x 1597 Lambert conformal). All fields
use the 12 UTC cycle at forecast hour 1. The dates are every 7th day from 2024-05-16 to
2025-05-08, entirely inside the **NBM v4.2** operational window. Each field is one GRIB2
message, range-fetched from the public NODD bucket and decoded to the integer percent codes
NOAA stores (0..100). There is one uint8 sample per field.

## Attribution and license

Data: NOAA / NWS Meteorological Development Laboratory, National Blend of Models, distributed
through the NOAA Open Data Dissemination (NODD) program, `s3://noaa-nbm-grib2-pds`
(https://registry.opendata.aws/noaa-nbm/).

License (AWS Open Data Registry entry `noaa-nbm.yaml`, re-read 2026-12-20, quoted):
"NOAA data disseminated through NODD are open to the public and can be used as desired.
NOAA makes data openly available to ensure maximum use of our data, and to spur and encourage
exploration and innovation throughout the industry. NOAA requests attribution for the use or
dissemination of unaltered NOAA data. However, it is not permissible to state or imply
endorsement by or affiliation with NOAA. If you modify NOAA data, you may not state or imply
that it is original, unaltered NOAA data."

The values are NOAA's stored integers, unpacked unchanged. The only reordering is the
standard row-direction handling of GRIB scan mode 0x50 (see below). Nothing here implies
NOAA endorsement.

## Source and selection

- File per day: `https://noaa-nbm-grib2-pds.s3.amazonaws.com/blend.<yyyymmdd>/12/core/blend.t12z.core.f001.co.grib2`
  (~150 MB, 294 messages) and its wgrib2-style `.idx` sidecar.
- The message is found by the **exact** `.idx` descriptor
  `CEIL:cloud ceiling:1 hour fcst:prob <914.5:prob fcst 5/7:probability forecast`, never by
  message number. It was message 199 on every probed date from 2024-01-05 to 2025-06-01,
  between `prob <152.4` and `prob <2011.68`, so the threshold string must match exactly.
  Byte length = the next line's offset minus this line's offset: 3,277,046 bytes on every
  day.
- `discover.sh` resolved all 52 byte ranges on 2026-12-20, together with each file's
  Content-Length and S3 ETag (single-part objects, so the ETag is the MD5 of the whole file),
  into `scripts/plan.tsv`. All 52 grid days were present. `download.sh` re-derives the range
  from the `.idx` and re-checks size and ETag by HEAD before each range GET. A changed
  upstream file is fatal. The message SHA-256 is pinned for the three days fetched during
  authoring (2024-08-15, 2024-11-14, 2025-02-13). Every realized SHA-256 is recorded in
  `downloads/<id>/messages.tsv` and in the sample index.
- Download: 52 x 3,277,046 = 170,406,392 bytes of messages plus about 1.1 MB of `.idx`.

### One NBM version only (v4.2)

- NBM **v4.2** became operational with the **2024-05-15 12z** run (NWS SCN 24-41, issued
  2024-04-11: "Effective May 15, 2024 ... beginning with the 1200 UTC model run"). v4.2
  changes the ceiling guidance: it removes the sky-cover/ceiling consistency check and
  extends Gridded LAMP ceiling use over coastal waters. In the bucket, the v4.1-only
  `grd2txt/` product directory exists for `blend.20240515/11/` and earlier and is absent
  from `blend.20240515/12/` on, which confirms the switch time.
- NBM **v4.3** was announced for the **2025-05-20 12z** run (SCN 25-34, issued
  2025-04-15). It adds a ceiling rule: ceilings built from cloud base under sky cover above
  57% may not be lower than 13,000 ft. The data itself shows no marker for this switch: the
  core `.idx` descriptors and GRIB section 1/3/4/5 headers are byte-identical from January
  2024 to June 2025. So the grid ends on 2025-05-08, 12 days before the announced date.
  Per the notice, a Critical Weather Day postpones an upgrade to a later weekday; it is
  not implemented earlier than announced.
- The GRIB2 headers carry no version field. Section 1 production status is 0
  (operational) on every probed day and is asserted.

Excluded on purpose (sibling or different quantities): the other ceiling thresholds, the
deterministic ceiling and cloud base, the visibility, precipitation-type, icing and thunder
probabilities, and all other cycles and forecast hours.

## Decoding and validation

`scripts/nbm_ceil_grib2.py` is a pure-stdlib GRIB2 section walker. For every message it
asserts:

- edition 2, discipline 0, centre 7 / subcentre 14 (NCEP / MDL), reference time
  `<date> 12:00`, production status 0, type of data 1, sections in the order 1,3,4,5,6,7
- grid template 3.30, 2345 x 1597, La1 19.229 / Lo1 233.7234, LaD = Latin1 = Latin2 = 25,
  LoV 265, Dx = Dy = 2539.703 m, **scan mode 0x50**
- product template 4.5, category 6 / parameter 13 (ceiling), generating process type 5,
  forecast time 1 h, surfaces 215 / 255, probability 5 of 7, type 0 (below lower limit),
  lower limit 91450 x 10^-2 m
- data template 5.0 with R = 0, E = 0, D = 0, nbits in 1..7 (7 on every probed day),
  original type 0, bitmap indicator 255, section 7 length = 5 + ceil(npts x nbits / 8)

The values are read MSB-first with a windowed reader. Each 512-value chunk is 448 whole
bytes and becomes one integer, so the whole section is never turned into a single integer.
Every value must be at most 100.

**Scan order.** Scan mode 0x50 means rows run south to north, the first row runs west to
east, and adjacent rows are stored in opposite directions (boustrophedon). The decoder
reverses every odd (0-based) stored row, so the sample is a plain row-major raster: 1597
rows from south to north, each with 2345 columns from west to east. This is the raster
wgrib2 and ecCodes return. On the probed fields, the mean absolute difference between
vertically adjacent points is about 50x smaller with this orientation than without it.
`verify.sh` re-checks the orientation on every field.

Output: `samples/<id>/ceiling_below_914m_probability_pct_u8/<yyyymmdd>.bin`, 3,744,965
uint8 values. Physical value = X %.

`verify.sh` (`scripts/verify_ceil.py`) re-derives every sample with its own section walker,
a per-value bit-accumulator reader and a direct index mapping for the reversed rows. It
requires byte equality with the built sample and also checks the index fields, the
manifest totals, and the date grid (recomputed independently and asserted inside the v4.2
window). It rejects:

- any code above 100
- fewer than 50 distinct codes
- duplicate samples
- a wrong row orientation
- any field in which a single code covers **80% or more** of the grid

## Probe statistics (authoring, 2026-12-20)

| day | distinct | code 0 | code 100 | mean |
| --- | --- | --- | --- | --- |
| 2024-08-15 | 101 | 24.4% | 0.9% | 20.9 |
| 2024-11-14 | 101 | 20.4% | 2.1% | 22.0 |
| 2025-02-13 | 101 | 9.3% | 2.1% | 34.8 |

The scout's probe of 2024-06-15 (that date lies in the window but not on this grid) found
code 0 at 25.7%, followed by a decaying tail (1: 8.7%, 2: 5.3%, 3: 3.5%), zeroth-order
entropy 5.05 bits/value, xz ratio 0.157. Code 0 is the largest single code in every probe
but far below the 80% fill limit, including in summer.

## Expected output

52 samples x 3,744,965 bytes = 194,738,180 bytes (one series, uint8).

## Relation to nearby accepted families

- `ecmwf_opendata_enfo_tpg1_exceedance_probability_grib_u8`: an exceedance probability too,
  but ECMWF ENS 24 h precipitation > 1 mm, on a 0.5% lattice (codes 0..200), global 0.4 deg.
- `noaa_hrrr_conus_tcdc_entire_atmosphere_pct_u8`: integer percent on a CONUS grid, but a
  deterministic HRRR total cloud cover analysis with a bimodal 0/100 histogram. This field
  is a calibrated probability with a smooth, decaying histogram, and there is no NBM source
  in the corpus.

Whether Strict v2 separates this field from those two can only be seen after the build.
