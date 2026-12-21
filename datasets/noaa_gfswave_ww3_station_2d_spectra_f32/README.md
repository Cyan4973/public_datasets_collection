# NOAA GFS-Wave (WAVEWATCH III, GFSv16) station 2-D wave spectra E(f,theta), float32

Modelled directional wave energy spectra from the operational NCEP GFS-Wave
model (WAVEWATCH III multi-grid, part of the GFSv16 package). The source is the
per-station spectral point output `gfswave.<station>.spec` on the NOAA Open Data
Dissemination bucket `noaa-gfs-bdp-pds`.

- One sample is one station-cycle file: 385 hourly spectra (forecast hours
  0-384). Each spectrum has 36 directions x 50 frequencies (0.035-0.964 Hz),
  so a sample holds 693,000 values, or 2,772,000 bytes as float32.
- Scope: 61 pinned station-cycles. That is 61 distinct stations in 10 ocean
  regions: NW Atlantic 13, NE Pacific 10, Central Pacific/Hawaii 7,
  S Pacific 6, Caribbean 5, S Atlantic/Africa 5, Gulf of Mexico 4,
  W Pacific 4, NE Atlantic/North Sea 4, Indian Ocean 3. They come from
  55 distinct cycles, monthly from 2021-06 to 2025-12 and spread over all
  four synoptic hours.
- Size: 169,092,000 primary bytes (42,273,000 values) from 472,977,530
  downloaded bytes.

## Source and pinning

`https://noaa-gfs-bdp-pds.s3.amazonaws.com/gfs.YYYYMMDD/HH/wave/station/bulls.tHHz/gfswave.<station>.spec`

Each cycle holds 4,036 `.spec` files. Only the 918 full-length station files
(7,753,730 bytes, 0-384 h) are candidates. The 0-180 h coastal point files
(3,645,782 bytes), the `.bull`/`.cbull` bulletins and GEFS-wave are never used.
`scripts/pinned_spec_files.tsv` pins date, cycle, station, size and the S3
ETag (a single-part MD5) for every file. The table was resolved on 2026-12-20
with ListObjectsV2 and HEAD requests. The same probe range-read the first block
of each file: every one was non-degenerate, with 1,460-1,630 distinct values
among 1,800.

The format is GFSv16 only. The first 985 bytes of every file are the tag line
`'WAVEWATCH III SPECTRA' 50 36 1` plus the frequency and direction tables.
Their sha256, `fec71898...`, was identical in every probed file from 2021-04
to 2026-12. `download.sh` rejects any file whose header digest differs. GFS
v16.3.0 (2022-11-29) falls inside the date range. The format and the spectral
discretization did not change. Whether v16.3.0 changed wave physics could not
be checked, because the NWS change notice is blocked from the probing network.

## Format and conversion

```
'WAVEWATCH III SPECTRA'     50    36     1 'spectral resolution for points'
 <50 frequencies, 8 per line> <36 directions in rad, 7 per line>
20220115 000000
'41001     '  34.68 -72.66    4478.6  19.16 329.4   0.32   1.9   <- station line, skipped whole
  0.695E-17  0.223E-17 ...  (1,800 values, 7 per line, frequency fastest)
20220115 010000
...
```

The station line holds lat, lon, depth, wind and current. Lat and lon can run
together (`36.75-122.42`), so the line is never tokenized. Each value token
`0.dddE+xx` is parsed with `float()` and packed as `<f`. Three significant
digits round-trip exactly through float32, and verify checks this for every
value. The order is native: time block, then direction row, then frequency
(fastest). A probe confirmed the axis order. Summing over directions with
frequency fastest gives a smooth spectrum with a peak and an f^-n tail. The
other order gives noise. Nothing is transposed or reordered. The frequency and
direction tables are the same in every file and go to
`filtered/<id>/ingest_stats.json`. They are not emitted as a series.

## Scripts

- `download.sh`: resumable curl (`-C -`, speed-limit stall detection, no
  `--max-time`). It checks size, MD5, the header digest, the first time line
  and the station name, then writes `SHA256SUMS`.
- `build.sh` -> `scripts/gfswave_build.py`: a line-based parser with these
  fatal checks:
  - the tag line and grid are `50 36 1`
  - the frequency and direction tables equal those of the first file
  - there are 385 blocks, with time lines at the cycle time + 0..384 h
  - the station name matches the pinned station
  - each block has exactly 1,800 tokens shaped `d.dddE+/-dd`
  - nonzero values are normal float32

  It excludes degenerate files: all zero, fewer than 1,000 distinct values,
  or one value at 80% or more. None is expected.
- `verify.sh` -> `scripts/gfswave_verify.py`: an independent parser that walks
  the bytes with a cursor and slices fixed-width 11-character fields. It
  checks byte equality with the samples, the 3-digit round trip, degeneracy,
  index fields and the manifest totals.

Logs go to `$DATA_DIR/logs/noaa_gfswave_ww3_station_2d_spectra_f32/`.

## License

NOAA NODD terms, quoted from the AWS Open Data Registry entry: "NOAA data
disseminated through NODD are open to the public and can be used as desired
... NOAA requests attribution". Do not imply NOAA endorsement. Do not present
the float32 re-encoding as unaltered NOAA data.

## Novelty notes

The nearest local families are `noaa_ndbc_wave_spectral_density_f64` (measured
1-D buoy spectra, 2-decimal fixed point) and the NDBC swdir/swr1 directional
coefficient families. This recipe is a model 2-D directional spectrum that
spans about 20 decades, at 32 bits. `novelty.py --url` crashed (ValueError
'Invalid IPv6 URL' on an existing recipe URL), so the URL check was done by
grep. No recipe or registry entry references `noaa-gfs-bdp-pds`, `gfswave` or
WAVEWATCH. An early Strict v2 feature-only check used float32 from 2 MB
prefixes of 4 pinned-style files. The nearest 32-bit family was
`spdf_rbspa_emfisis_wfr_bfield_psd_f32`, at fdist 0.206, above the 0.15 clone
threshold. The codec metrics have not been measured yet.
