# movebank_lifetrack_white_stork_eobs_gps_lonlat_f64

GPS fix positions of white storks (*Ciconia ciconia*) tagged in Bavaria between 2014 and 2023 with e-obs
solar GPS-acceleration tags. Source: Movebank Data Repository, Fiedler W, Leppelsack E, Leppelsack H,
Stahl T, Wieding O, Wikelski M. 2024, doi:10.5441/001/1.v1cs4nn0_2, **CC0 1.0**.

## Output

Two primary float64 series, little-endian IEEE-754, paired file for file:

| series | source field | meaning |
|---|---|---|
| `eobs_gps_location_long_f64` | `location-long` | WGS84 longitude, decimal degrees |
| `eobs_gps_location_lat_f64` | `location-lat` | WGS84 latitude, decimal degrees |

One sample per deployment, keyed by (`tag-local-identifier`, `individual-local-identifier`). Each sample
is the deployment's full visible GPS track in timestamp order. Long tracks are not sharded. The README
lists a reference-data CSV, but the package does not publish it as a bitstream, so deployments come
from the GPS rows themselves and no deploy-on/off trimming is applied.

Width: Movebank prints e-obs coordinates on a 1e-7 degree lattice, which means 9-10 significant digits
at 10-50 degrees. The float32 spacing at 49 degrees is about 3.8e-6, so these values need float64.
Every stored double is the correctly rounded value of its token, and build checks the round trip.

## Rules (identical in build and verify)

- The header must equal the pinned 31 columns. Every row must have sensor-type `gps`, taxon
  `Ciconia ciconia` and the study name, otherwise the run fails.
- Rows dropped and counted: `visible=false` (Movebank's union of the algorithm, import and manually
  marked outlier flags), empty coordinates (fix failures), `eobs:status` other than `A` or empty,
  exact (0,0), and malformed rows (fatal above 0.1%).
- A coordinate token must look like `-?\d{1,3}(\.\d{1,7})?` and be in range, otherwise the run fails. The one exception is
  Movebank's Java `Double.toString` export, which prints |x| < 1e-3 in scientific form (`-9.951E-4`, `4.76E-5`,
  longitudes next to Greenwich). Those tokens are accepted only when their exact decimal expansion has at most 7
  decimals; 126 of them are kept and counted. The 38 tokens printed with 17-digit float noise
  (`10.805658399999999`) all sit in `visible=false` rows, which are dropped before parsing.
- Within a deployment, rows are sorted by (timestamp, event-id). A duplicate timestamp keeps the lowest
  event-id and the others are counted (fatal above 5%).
- Deployments excluded and recorded in `filtered/<id>/ingest_stats.json`:
  - fewer than 1,000 kept fixes;
  - a coarser lattice (maximum token decimals below 7);
  - a mixed lattice (7-decimal share below 0.85, where 0.90 is expected because trailing zeros are
    stripped);
  - fewer than 10 distinct values.
- Fix cadence varies with the tag schedule and solar charge: 5-min fixes while charged, longer intervals
  when the battery is low, and 1 Hz GPS bursts. In the realized output 44% of fixes follow a step of 60 s or
  less; 8 deployments (2.20M of 5.09M fixes, mostly 2020 tags) have a median step of 1 s. It is the same e-obs generation process throughout. The
  index records step quantiles and the maximum gap per deployment. Gaps are never filled.

Verify runs a separate parse: it reads the zip central directory itself, inflates with raw zlib against
the CRC, converts each coordinate exactly as sign*int(digits)/10**k, and parses dates with Hinnant's
algorithm. It then re-derives every byte and index field.

## Realized scope (2026-12-16 build)

- 5,150,218 GPS rows, of which 5,089,383 kept. Dropped: 36,778 `visible=false`, 23,784 empty
  coordinates, 273 with a non-A status. No null island, malformed rows or duplicate timestamps.
- 67 deployments seen and 66 included. Tag 3025 is excluded with 941 fixes.
- 66 samples per series and 5,088,442 doubles per series, i.e. 40,707,536 B per series and 81.4 MB in
  total. Fixes per deployment: min 1,145, median 17,462, max 804,170.
- Every included deployment tops out at 7 decimals, with a 7-decimal share between 0.891 and 0.923, so
  no coarse or mixed lattice was found.

## Caveats

- With no reference data, tails recorded after a bird's death or a tag drop are kept when their fixes
  are visible. They are the same sensor process, but stationary.
- Lon and lat are separate series. If Strict v2 flags them as sibling clones, keep latitude.

## Scripts

`download.sh` (pinned MD5 and size, resumable), `build.sh` (self-test, then metadata check, then build),
`verify.sh`, and `scripts/stork_gps.py`. All use only the Python standard library.
