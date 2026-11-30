# FoMo Navtech CIR-304H spinning-radar polar power scans (uint8)

Raw polar power scans from the Navtech CIR-304H 76-77 GHz FMCW mechanically
spinning radar mounted on the FoMo Clearpath Warthog UGV (Norlab, Université
Laval). The robot drove six repeated trajectories in the Forêt Montmorency
boreal research forest (Québec) across 12 deployments from Nov 2024 to Nov 2025:
deep snow, spring thaw, summer foliage, gravel roads and a quarry.

- Source: anonymous AWS Open Data bucket `s3://fomo-dataset`
  (https://registry.opendata.aws/fomo-norlab/).
- Licence: CC BY 4.0, from the bucket's own `LICENSE.txt` (pinned SHA-256,
  re-checked by download, build and verify). The ODR yaml says the same.
  Cite Boxan et al., IJRR 2026, doi:10.1177/02783649261491481.
- One sample = one whole 360° revolution (natural record = one
  `navtech/<timestamp_us>.png`). The sample is 400 azimuths × 6848 range
  bins of uint8 power, azimuth-major, 2,739,200 bytes.
- Scope: 118 scans, two per trajectory (at 1/3 and 2/3 of the trajectory's
  radar time span), from 59 of the 60 trajectories, covering all 12
  deployments. That is 323,225,600 primary bytes from ~141 MB of PNGs.

## Source layout (Oxford RobotCar / Navtech polar convention)

Each PNG is 8-bit grayscale, 6859 × 400, non-interlaced. Each row is one
azimuth:

| PNG columns | content | emitted |
|---|---|---|
| 0-7 | little-endian int64 azimuth timestamp (µs) | no (validated) |
| 8-9 | little-endian uint16 encoder (0..5599, step 14) | no (validated) |
| 10 | zero pad | no (validated) |
| 11-6858 | 6848 received-power range bins | **yes** |

The probe confirmed this layout on real scans. Row 0's timestamp equals the
filename, azimuth timestamps step ~625 µs (≈0.25 s per revolution), the
encoder steps by 14 and wraps at 5600, and the pad is 0. The build fails if
any scan breaks these properties, so a mis-split column layout cannot pass.

## Excluded trajectory

The trajectory `data/2025-04-15/red_2025-04-15-51-56/` has the right IHDR, but
its PNGs are ~2.46 MB instead of ~1.2 MB and decode to scrambled content. The
"metadata" columns hold random int64 values, encoder values up to 46404 and a
non-zero pad. The power area has no range fall-off and uses all 256 codes.
This looks like a corrupt or misaligned export, so the whole trajectory is
left out rather than mixed in. Its sibling `blue_2025-04-15-16-16` is normal
and is included.

## Files

- `download.sh` runs a liveness check (1-byte range GET), then fetches
  `LICENSE.txt` and checks its SHA-256 and CC BY 4.0 text. It then fetches
  the 118 pinned PNGs with `curl -fL -C - --retry 10 --speed-limit 1024
  --speed-time 120` into `.part` files. Each file must match its pinned size
  and MD5 (= ETag) and pass a full decode and metadata check before rename.
- `build.sh` runs the self-test, then `scripts/fomo_build.py build`. It
  writes the samples, `index/<id>/samples.jsonl` and
  `filtered/<id>/ingest_stats.json` (per-scan metadata checks).
- `verify.sh` runs the self-test, then `scripts/fomo_verify.py`, which uses
  an independent decoder (`scripts/fomo_verify_decode.py`), byte-compares
  every sample, recomputes every index field and statistic, and checks the
  directory and manifest counts.
- `scripts/fomo_pins.py` holds the pinned keys, sizes and ETags, plus the
  licence hash.
- `scripts/discover.py` is the one-off resolver that produced the pins
  (ListObjectsV2 + start-after bisection, IHDR range GETs). It is not run by
  `download.sh`.
- `scripts/selftest.py` runs 211 synthetic PNG round-trips (filters 0-4,
  split IDAT, ancillary chunks, a full-size synthetic scan) and malformed-input
  rejections.

## Index statistics

Each `samples.jsonl` row carries the usual fields plus:

- `source_key`, `source_etag_md5`, `deployment`, `trajectory`, `scan_timestamp_us`
- `sha256`, `min`, `max`, `distinct_values`, `mean`
- `zero_fraction`, `dominant_value` and `dominant_share` (the most frequent
  code; across the 118 built scans it is always 0, at 6.7-9.4 %)
- `far_range_noise_floor`: the median code of the outer eighth of range bins
  (bins 5992-6847; realized 15-17)
- `noise_floor_fraction`: the share of all cells at or below that floor
  (realized 0.290-0.353, mean 0.325)

Realized over the 118 scans: 112-150 distinct codes per scan, max code
122-160, mean code 21.5-25.8. The build rejects scans where one value exceeds
50 %.

## Notes and caveats

- Nearest existing 8-bit families by byte statistics are likely
  `canoe_oculus_m3000d_imaging_sonar_polar_u8`, the SAR backscatter
  families, `noaa_nexrad_level3_nids_radials_u8` and hillshade rasters. The
  native bytes are kept without padding or transformation.
- The source PNGs (Sub filter + deflate) are ~42-45 % of the raw power
  matrix size. The power codes are low-entropy (112-150 distinct values per scan) with a
  strong range-dependent mean (≈40 near range down to ≈14 far range).
