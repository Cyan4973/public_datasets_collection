# NOAA Hawaii 2018 SPL100 lidar GPS-time float64 development

## Outcome

Accepted `noaa_hawaii2018_spl100_lidar_gps_time_f64`: native float64 per-point GPS time from 26 whole COPC tiles of NOAA Digital Coast project 9635. That project is the 2018-2020 NOAA/USGS Big Island of Hawaii survey, flown with a Leica SPL100 single-photon airborne lidar.

The family is distinct from the two accepted 64-bit lidar GPS-time families:
- `dc_lidar_2015_gps_time_f64`: linear-mode, multi-return.
- `noaa_shoals1000t_bluehillbay_topobathy_gps_time_f64`: 2.5 kHz bathymetric.

The SPL100 splits each 50 kHz pulse into 100 beamlets and records single-photon returns. Every photon of a pulse carries a bit-identical timestamp, so the stream has heavy runs of repeated doubles: 8.6-47.9 values per distinct timestamp. Strict v2 measures the family as STRONG.
- Nearest family: `tr_train:gharchive_created_us`, fdist 0.41.
- The existing lidar GPS-time families are at fdist about 1.5 (d_bf 1.3-2.4).
- The production model trails the depth-3 oracle by 14.7%.

## Source and rights

- Source: NOAA NODD bucket `noaa-nos-coastal-lidar-pds`, prefix `laz/geoid12b/9635/`. It holds 8,630 COPC tiles of 1 km by 1 km, last modified 2026-08-05. Access is anonymous.
- Project metadata: `metadata_2018_big_island.xml` (InPort 68082), pinned by SHA-256 `a7893eec…`. It records sensor "Leica SPL 100", pulse rate 50.0 kHz and wavelength 532 nm. The publisher decimated the cloud to ≥ 8 pts/m² and removed excess flight-line overlap.
- Downloaded tiles: 26, totalling 511,485,069 bytes. Each is pinned by key, size, multipart S3 ETag (recomputed locally), SHA-256, STAC `pc:count` and STAC GpsTime statistics.
- License: the AWS Open Data registry entry `noaa-coastal-lidar` says "NOAA data disseminated through NODD are open to the public and can be used as desired". NOAA requests attribution and forbids claims of endorsement. The project ISO metadata gives "Access Constraints: None". This is the same basis as the accepted SHOALS recipe. The STAC items also carry a non-SPDX `CC-BY-1.0` property, which is no more restrictive than the NODD terms.

## Shape and conversion

Each natural record is one whole COPC tile, and each tile becomes one sample. `tools/laz/laszip.py` `iter_chunks` decodes the tile (LAS 1.4, compressed PDRF 6, LASzip compressor 3, POINT14 v3, variable chunks). The 8 bytes at offset 22 of every 30-byte record are then copied unchanged into a little-endian float64 array.

Stored COPC node order is preserved: points are time-sorted within each node, with one backward jump per chunk boundary. Nothing is filtered, reordered or imputed, and no other fields are emitted.

Tile selection is deterministic and uses metadata only (`scripts/discover_sources.py`):
- `201803*` prefix, which means one deployment and one month, and excludes the stray 2011 tile and the 2019-20 deployment;
- whole 1 km footprint;
- minimum Z over 100 m, so the tiles are inland with no water;
- object size under 30 MB;
- STAC time span inside March 2018.

The size rule biases the selection toward sparse, high-elevation lava tiles that are almost all single-return. The README discloses this. The builder relaxed the screener's per-tile repeat-fraction floor from 0.8 to 0.6, while keeping the multiplicity ≥ 5 floor and the pulse-lattice check. That keeps 11 tiles with repeat fraction 0.695-0.799; they have the same sensor, month, unit and lattice.

## Accepted output

- Primary series: `spl100_gps_time_f64` (float64, little-endian, `native_numeric`)
- Samples: 26
- Primary values: 74,172,573
- Primary bytes: 593,380,584
- Smallest sample: 1,715,247 values
- Median sample: 2,811,348 values
- Largest sample: 4,079,024 values
- Value range: 204,057,477.603 to 206,471,505.164 s (2018-03-02 to 2018-03-30)
- Equal-to-previous fraction: overall 0.841, per tile 0.695-0.926
- Values per distinct timestamp: overall 19.3, per tile 8.6-47.9
- Backward steps: 3,270 in total, all at COPC chunk boundaries
- Aggregate SHA-256 of the sample SHA-256s: `226bf54dffdf3a4cc48122cf0aee10a6e4a90736603bef347a6044b827b06719`

## Judge checks

- **Gate:** `gate.py` PASS, no warnings.
- **verify.sh (my own run):** exit 0. It re-hashed every tile (SHA-256 and recomputed ETag), re-decoded it, extracted the field through a separate `struct.iter_unpack` path, and byte-compared all 26 samples. It also checked the index min/max and the manifest totals.
- **build.sh:** uses only local files.
- **Bytes (stdlib inspection of 6 tiles):**
  - Values fall in the March 2018 adjusted-standard GPS range; every tile has global_encoding 17.
  - Positive steps cluster at 672 ulp (2.003e-5 s, about 50 kHz) with ±8-ulp jitter, plus integer multiples where the publisher decimated pulses.
  - The low 3 mantissa bits are always zero, an intrinsic quantization of about 0.24 µs. The values are native f64, not a widened representation.
  - Run lengths are natural.
- **Decoder integrity:** every chunk is monotone in time (3,270 backward steps against 3,326 chunk boundaries). With the bit-identical COPC extent and the STAC, XYZ-bounds and points-by-return cross-checks, this shows the scanner-channel path, which has no test fixture yet, decodes correctly on channels 0-3.
- **Near-duplicates:** pairwise timestamp-set Jaccard is below 0.01 for every pair of the 26 tiles, so no tile duplicates another.
- **Rights:** I read the AWS registry license text and the downloaded ISO XML constraints myself.
- **Novelty:** `novelty.py` (URL, terms, type/instrument/archive) finds no prior SPL100, Hawaii or 9635 material in local, registry, ledger or downstream layers. The modality (lidar GPS time at 64-bit) already exists, so the label is `new_content_same_modality`.
- **Strict v2:** STRONG, with no redundant series, sibling clones, fill warnings or interleave warnings.
- **Documentation note:** the manifest and README describe the lattice as "~19.79 µs". That is the minimum jittered step; the dominant pulse period is 20.03 µs. The imprecision does not affect the bytes.
