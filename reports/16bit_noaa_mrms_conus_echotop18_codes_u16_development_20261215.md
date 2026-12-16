# NOAA MRMS CONUS EchoTop_18 uint16 development

## Outcome

Accepted `noaa_mrms_conus_echotop18_codes_u16`: 16 complete CONUS NOAA
Multi-Radar/Multi-Sensor (MRMS) 18 dBZ echo-top height mosaics from 2024. Each is
emitted as the native GRIB2 data-template-5.41 16-bit integer codes, one field per
sample.

This is the first echo-top height field in the corpus and the first recipe from
the `noaa-mrms-pds` bucket. The nearest radar families hold different quantities:
- `dwd_radolan_rw_precip_i16` (precipitation accumulation)
- `noaa_nexrad_level3_nids_radials_u8` (polar reflectivity bins)
- `sevir_vil_storm_events_u8` (vertically integrated liquid)
- `unidata_nexrad_level2_khgx_beryl_zdr_u16` (differential reflectivity)

The underlying WSR-88D network is already represented, so the novelty is a new
quantity, not a new modality. Strict v2 measured STRONG: the nearest family is
`tum_rgbd_depth_u16` at fdist 0.566, best_bf 67.4, transformer gap -6.43%.

## Source and rights

- Source: NOAA NODD public bucket `s3://noaa-mrms-pds` (us-east-1), prefix
  `CONUS/EchoTop_18_00.50/`, anonymous HTTPS.
- Objects: 16 `.grib2.gz` files, one GRIB2 message each, pinned in
  `scripts/plan.tsv` with key, size and MD5 (the S3 ETag). Total download
  15,844,034 bytes (343,826 to 1,828,059 bytes per object).
- License: AWS Open Data Registry `datasets/noaa-mrms-pds.yaml`. Its License field
  says "NOAA data disseminated through NODD are open to the public and can be used
  as desired". NOAA requests attribution and forbids implying endorsement. The
  University of Oklahoma commercial licence in the same entry covers the MRMS
  software, not the disseminated data.
- Product identity: GDAL `grib2_table_4_2_local_MRMS.csv` lists
  `209,3,44,"EchoTop_18","Echo Top - 18 dBZ","km MSL"`.

## Shape and conversion

Each natural record is one complete CONUS analysis field: one GRIB2 message on the
0.01 deg grid, 7000 x 3500 points (La1 54.995, Lo1 230.005, scan mode 0).

The decode path, in pure-stdlib Python:
1. gunzip the object.
2. Walk GRIB2 sections 0-8 and assert the pinned layout: discipline 209, centre
   161, category 3 / number 44, template 5.41, R=-3000.0, E=0, D=3, 16 bits,
   bitmap indicator 255.
3. Take the section 7 PNG (IHDR 7000x3500, 16-bit grayscale, no interlace) and
   verify the chunk CRCs.
4. Inflate the concatenated IDAT and undo PNG filters 0-4. All five occur in
   every field.
5. Byte-swap big-endian to little-endian.

The codes are not converted to km or requantized. The physical value is
(X - 3000)/1000 km MSL:
- X = 0: outside radar coverage, a static footprint of about 33.5% of the grid.
- X = 2000: no echo inside coverage.
- X >= 3500: echo-top heights (0.5 km and above). The ceiling is 22000 (19 km),
  the top level of the MRMS 3-D grid.

Echo codes concentrate on 500 m and 1 km multiples (30-52% of echo points), as
the MRMS vertical grid levels would produce. Days were chosen across all four
seasons and across quiet, severe-convective and tropical-cyclone regimes. The
sample is the first object at or after 21:00 UTC on each day (realized
21:00:35-21:00:42).

## Accepted output

- Primary series: `echotop18_codes_u16` (uint16, little-endian, native_numeric)
- Samples: 16
- Values per sample: 24,500,000 (49,000,000 bytes)
- Primary values: 392,000,000
- Primary bytes: 784,000,000
- Code 0 share per field: 33.36%-33.87%
- Code 2000 share per field: 62.09%-65.92% (largest single-code share 65.92%)
- Echo points per field: 126,692 (2024-02-09) to 1,113,994 (2024-09-26, Helene);
  8,467,440 in total
- Distinct codes per field: 1,923-5,652
- Max code per field: 17,000-22,000
- Codes in (0, 2000): none

## Judge checks

- `gate.py staging/noaa_mrms_conus_echotop18_codes_u16`: PASS, no warnings.
- `verify.sh`, which I ran myself: exit 0 in 72 s. All 16 samples matched the
  independent re-derivation (separate walker, naive unfilter) byte for byte, and
  the manifest totals match.
- build.sh and the verifier contain no network calls. No credentials in any
  script.
- Header check with my own struct parser on 4 objects: section 4 (0,3,44);
  section 5 npts 24,500,000, template 41, R -3000.0, E 0, D 3, nbits 16;
  generating-process bytes identical; PNG IHDR...IEND.
- Byte inspection of all 16 samples. I measured the value histograms, the absence
  of codes in (0, 2000), echo percentiles (seasonal: Jan p50 5.75 km, Jul derecho
  p50 11.5 km) and lattice fractions.
- Spatial checks:
  - Code 0 sits at Mexico, the Atlantic, Hudson Bay and the deep Gulf. Code 2000
    sits at Kansas, Chicago, Denver and Seattle.
  - The Helene field has 34% echo in the Southeast box, against 6% on 2024-01-15.
  - Neighbour equality is about 0.96-0.99 both horizontally and vertically,
    against about 0.5 for random pairs, which confirms the row-major orientation
    and that there is no interleave.
- I opened the NODD licence YAML and the GDAL MRMS table myself.
- novelty.py `--url`/`--terms`, `--type`/`--instrument`/`--archive` and
  `--vocabulary`: only the candidate itself matched. Registry grep: the only
  GRIB2 precedent is `ecmwf_opendata_ifs_vo500_grib_u16`, accepted as native
  codes.
- Sample count: 16 is below the soft guidance of about 20, but each natural
  record is 49 MB and the 1 GB cap allows at most 20. 784 MB is already far above
  the roughly 100 MB that downstream sub-samples per family, so I did not request
  a repair.
