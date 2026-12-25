# ERA5 hourly precipitation type (ptype) codes, global 0.25°, uint8

This recipe takes complete global hourly fields of the ERA5 diagnosed **precipitation type**
from Google's ARCO-ERA5 Zarr store
(`gcp-public-data-arco-era5/ar/full_37-1h-0p25deg-chunk-1.zarr-v3`, variable `precipitation_type`).
Each field is stored as its native ECMWF GRIB code-table-4.201 integer in uint8:

| code | meaning |
|---|---|
| 0 | no precipitation |
| 1 | rain |
| 3 | freezing rain |
| 5 | snow |
| 6 | wet snow |
| 7 | mixture of rain and snow |
| 8 | ice pellets |
| 12 | freezing drizzle (allowed; not seen in the probes) |

## Scope

- 206 samples. Each sample is one hourly Zarr chunk `[1, 721, 1440]`, written as a raw uint8
  `[721, 1440]` raster (latitude 90N→90S, longitude 0→359.75E, row-major, as stored).
- Time indices are `t = 350640 + 3701·k` hours since 1900-01-01, for k = 0..205, so the samples run
  from 1940-01-02T00Z to 2026-07-21T17Z. The 3,701-hour stride steps the UTC hour and the season
  forward every time: all 24 hours and all 12 months occur, and the years span 1940 to 2026.
- 1940-01-01T00 (index 350616) is excluded because that chunk is all NaN fill: ERA5 has no
  ptype for the first hours of the record.
- Everything stays before the store's `valid_time_stop` (final ERA5, 2026-09-30). Nothing comes from the
  ERA5T-only period (`valid_time_stop_era5t` 2026-12-19).
- Output is 213,877,440 bytes and the download is about 123.7 MB.

## Conversion

1. `download.sh` fetches `.zmetadata` and checks its content: dtype `<f4`, chunks, blosc/lz4 with byte
   shuffle, fill NaN, dims, `short_name = ptype`, `units = code table (4.201)`, time units and the
   valid-time attrs. ARCO rewrites the file daily, so it is not hash-pinned. The script also fetches
   the CDS catalogue record (the licence field must be `CC-BY-4.0`) and the 220 Zarr objects pinned
   by size and GCS MD5 in `chunk_plan.tsv` (itself hash-pinned).
2. `build.sh` decodes each chunk with `scripts/blosc1.py`, a Blosc1 frame decoder that handles
   LZ4 streams, the unsplit leftover block, negative-csize run streams and memcpyed frames
   or streams. It uses liblz4 through ctypes when available and otherwise a pure-Python LZ4
   decoder. The decoder self-tests on synthetic frames. After decoding, the build unshuffles
   with typesize 4, reads little-endian float32 and maps every distinct float to its code. It fails on NaN, on a value more than 1e-3
   from an allowed code, or on two float representations for one code. It also checks the
   time coordinate (time[t] == t) and the lat/lon axes.
3. `verify.sh` re-decodes every chunk with the pure-Python LZ4 path, maps each value on its own,
   compares the bytes and SHA-256 of every sample, and checks the index, the manifest totals, the
   scope (years, hours, months, final-ERA5 window) and non-degeneracy (at least 3 codes, no code at 80% or more).

## Notes and caveats

- **Float representation.** ERA5 GRIB packing decodes the codes to floats slightly off the
  integers (1.0000458, 4.9999847, 6.00003, 6.99995, 3.0000153). The newest sample
  (2026-07-21, written by ARCO's newer ERA5T ingest) stores exact integers instead.
  After rounding both give identical codes. Each sample's float representation is recorded in
  `filtered/<id>/ingest_stats.json`.
- **ERA5T provenance.** The GCS generation timestamps show that chunks after the 2023 bulk load
  were written a few days after their valid time by the ERA5T daily update and never rewritten.
  ARCO still declares them final through `valid_time_stop`. ECMWF states that ERA5T becomes final
  ERA5 unchanged unless a problem is found. Ten of the 206 samples fall in that period.
- **Code mix** (probed hours): about 30–35% zeros, 37–43% rain, 17–31% snow, 1–5% wet snow,
  under 2% rain/snow mix, and well under 1% freezing rain and ice pellets.

## Licence

The CDS catalogue record for `reanalysis-era5-single-levels` declares `"license": "CC-BY-4.0"`.
The ARCO-ERA5 README says: "Yes, you can use our ERA5 data according to the terms of the Copernicus
license." Please cite Hersbach et al. (ERA5, DOI 10.24381/cds.adbb2d47) and Carver & Merose (2023,
ARCO-ERA5). Contains modified Copernicus Climate Change Service information. Neither the European
Commission nor ECMWF is responsible for any use of it.
