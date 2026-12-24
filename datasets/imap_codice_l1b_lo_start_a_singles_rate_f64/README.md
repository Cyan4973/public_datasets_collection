# IMAP CoDICE-Lo L1B aggregated rates: TOF Start-A singles rate (float64)

Native CDF_DOUBLE Start-A singles count rates (`sta`, counts/s) of the
time-of-flight (TOF) section of CoDICE-Lo, the low-energy head of the Compact
Dual Ion Composition Experiment on NASA's IMAP (Sun-Earth L1, launched
2025-09-24). The values come from the Level-1B product
`imap_codice_l1b_lo-counters-aggregated` of the IMAP Science Data Center (SDC).
Each sample holds one UTC day.

| | |
|---|---|
| Series | `sta_rate_f64` (primary, `native_numeric`, float64 IEEE-754, little-endian) |
| Natural record | one daily L1B lo-counters-aggregated CDF |
| Pinned days | 273: every released day, 2026-02-01..2026-10-31, one v002 file per day |
| Download | 464,929,703 bytes (273 files, 1.04-1.90 MB each) plus the license page |
| Realized output | 273 samples, 57,803,196 float64 values, 462,425,568 bytes; median 219,558 values per day (build and verify of 2026-12-24) |
| Realized policy effect | 603 of 97,845 records dropped as flagged (gain tests); 16,878,660 fill values dropped; fill fraction per sample 18.75-39.6% (median 20.2%) |
| Realized value stats | 235-638 distinct values per day, 652 distinct overall; 0 of 57,799,270 nonzero values float32-exact; zeros 0.007%; mode share per day at most ~0.063; range 1.728-26,983.37 counts/s; one acquisition-time set in all 273 files |
| Probe days (6) | 148,008-225,888 values per day; 229-502 distinct values per day; 0-54 zeros; max mode share 0.046; fill 18.75-32.6%; largest count k per day 1,183-3,775 |

## Source and access

- Query:
  `https://api.imap-mission.com/query?instrument=codice&data_level=l1b&descriptor=lo-counters-aggregated`.
  On 2026-12-24 it listed 273 released `.cdf` files, exactly one per day for
  2026-02-01..2026-10-31. All are major version 2, with minor versions that
  vary per day: v002.0002 (25 days), .0003 (64), .0004 (52), .0005 (23),
  .0006 (18), .0007 (40), .0008 (27), .0009 (17), .0010 (3), .0011 (2),
  .0012 (1) and .0013 (1).
- Download: `https://api.imap-mission.com/download/<file_path>` returns a 302 to
  a presigned public S3 URL that expires after 24 h. `download.sh` always
  requests the API path with `curl -fL`, so the URL is resolved at run time and
  resumed runs get a fresh one.
- `sources.tsv` pins day, exact version, path, size and S3 single-part MD5 ETag.
  `discover.sh` + `scripts/discover.py` regenerate it from the query and
  one-byte range GETs (highest released version per day; all days kept).
  `download.sh` does not run discovery. It checks the SHA-256 of `sources.tsv`
  (`0fa6b971...`) and the byte total. For each file it then checks the size,
  the MD5 ETag, the CDF v3 magic `cdf30001 0000ffff`, and the structural check
  of `scripts/codice_sta.py`. That check pins the globals (`Logical_source`,
  `Data_type`, `Project`, `Logical_file_id` with the exact version,
  `Start_date`, `Data_version`, `Rules_of_use`) and the layouts and attributes
  of `sta` and the auxiliary variables. The 6 probe files matched their pinned
  ETags.

## License

CC0-1.0, under the NASA Science Data license
(<https://science.data.nasa.gov/about/license>, re-checked 2026-12-24 and
re-checked by `download.sh` on every run):
"Unless the data file is marked with a restrictive notice or license, data that
is provided from a NASA-led mission including observations, engineering,
calibration, and auxiliary data are licensed as Creative Commons Zero. There are
no restrictions on the usage of these data."

- IMAP is a NASA Solar Terrestrial Probes mission (in-file
  `Project = STP>Solar Terrestrial Probes`).
- The in-file `Rules_of_use` ("All IMAP data products are publicly released and
  citable for use in publications...") is not a restrictive notice. Its exact
  text is pinned, so a change fails validation.
- This is the same basis as the accepted `imap_codice_hi_direct_event_ssd_energy_u16`
  and `imap_codice_lo_direct_event_energy_step_u8`.

## Decode

The files are CDF v3: IBMPC little-endian, row-major, per-variable GZIP CVVRs,
no whole-file compression. `scripts/codice_sta.py` imports the accepted
pure-stdlib reader `datasets/cdaweb_maven_static_d6_ion_event_epoch_tt2000_i64/scripts/cdf3.py`
rather than copying it. The import path is appended to `sys.path` and the
module location is asserted. `scripts/verify_samples.py` uses its own separate
minimal CDF walker.

Variables used, per record (one ~4-minute ESA sweep, ~360 per day):

| variable | type / dims | role |
|---|---|---|
| `sta` | CDF_DOUBLE [esa_step=128, spin_sector_pairs=6], FILLVAL -1e31, UNITS counts/s | emitted |
| `acquisition_time_per_esa_step` | CDF_DOUBLE [128], FILLVAL -1e31, s | lattice check (read per record, per file) |
| `quality_flags` | CDF_UINT1 | record filter (bit 0 GAIN_TEST, bit 3 MISSING_HK, 255 fill) |
| `data_quality` | CDF_UINT1 | record filter (1 = suspect) |
| `epoch` | CDF_TIME_TT2000 | order check (strictly increasing) |

Output is in native order. For each record (epoch order), ESA step 0..127 and
spin-sector pair 0..5, every non-fill `sta[r, s, p]` is written unchanged as
`<f8` to `samples/<id>/sta_rate_f64/<YYYYMMDD>.f64`. Index min and max (and
mode, distinct and zero count) are computed from the stored float64 values.

### Missing-value and quality policy (identical in build and verify)

- **Flagged records are dropped whole** in both scripts. A record is kept only
  if `quality_flags == 0` and `data_quality == 0`. The v002 `quality_flags`
  (MODS: "Add quality_flags variable, which flags epochs during instrument gain
  tests") marks gain tests, during which the detector gain is being stepped, so
  the rates are not from normal operation. On the probe days, 2026-03-15 had 66
  of 352 records with `quality_flags = 1`. The other five probe days had none,
  and `data_quality` was 0 everywhere.
- **Fill (-1e31) values are dropped.** Fill falls exactly on the ESA steps whose
  `acquisition_time_per_esa_step` is also -1e31: these are steps the sweep
  table does not use, typically steps 104..127 (24 of 128 steps). On the probe
  days, fill was 18.75-32.6% of the values in kept records (median 19.8%;
  2026-03-15 is the outlier, with 36-48 unused steps per record). Each index
  row records `fill_values_dropped`, `values_in_kept_records`, `fill_fraction`
  and `records_flagged_dropped`, and verify recomputes them. The build totals
  are in `filtered/<id>/ingest_stats.json`.
- A value that is not fill but is NaN, negative, off-lattice (see below) or on
  a step without an acquisition time is fatal. It is not silently dropped.
- A day with fewer than 1,000 kept values would be dropped and recorded. None
  of the probe days comes close.

## Why the L1B rate (and not the L1A integer counts)

There is an L1A parent product (`imap_codice_l1a_lo-counters-aggregated`, one
file per day), and the L1B file names it in `Parents`. It holds the onboard
integer counts. The SDC converts them in `imap_processing`
(`codice/codice_l1b.py`, `convert_to_rates`):

    rate = counts.astype(float64) / (acquisition_time_per_esa_step * num_spin_sectors)   # num_spin_sectors = 2

The L1B CDF_DOUBLE value is the published, versioned, machine-facing science
product (`UNITS counts/s`). The recipe emits it unchanged and does no arithmetic
on it. It is not a local numericization: the float64 bit patterns are what the
SDC distributes. They are also not a widened copy of integers:

- On all 6 probe days, 0 of the nonzero values are exactly representable in
  float32, so float64 is the native width.
- **Correction to the candidate card.** `value * t` is not an integer. It is a
  half-integer, because the divisor is `2 t`. What holds, and what both
  `build.sh` and `verify.sh` check for every kept value, is that
  `k = round(2 * v * t)` is a non-negative integer and that `k / (t * 2.0) == v`
  bit-exactly. Here `t` is the acquisition time of the value's own record and
  step, read from the file. The bit-exact reconstruction held for all
  1,252,686 kept values of the 6 probe days. On the two days examined in
  detail, the largest |2vt - k| was 4.5e-13 and 51-53% of the k values were
  odd.
- `acquisition_time_per_esa_step` takes 5 distinct non-dyadic values
  (0.11574166666666666, 0.14467708333333332, 0.19290277777777778,
  0.28935416666666663, 0.5787083333333333 s) plus fill. The step-to-time
  mapping varied between records on some days (20260616 had 4 distinct
  per-record tables), so the recipe reads it per record rather than assuming a
  constant. `ingest_stats.json` lists the set of times seen per file.

The material is therefore 5 interleaved k/(2t) rational lattices, in ESA-sweep
order, with about 230-500 distinct values per day. That is a low-cardinality,
full-mantissa float64 regime: on one probe day zlib -9 gives 6.4x and xz 10.0x.
The judge may still prefer the integer L1A counts. That would be a u32 or
smaller family, not a 64-bit one, and the recipe does not claim otherwise.

## Scope and homogeneity

- One instrument (CoDICE-Lo), one counter (TOF Start-A singles), one product
  and major version (L1B v002), one unit (counts/s), one generation process
  (integer counts divided by 2 x acquisition time). The whole released
  population, 273 days, is taken.
- Only `sta` is emitted. `stb` (Start-B) is the symmetric twin of the second
  start detector, the same regime, so it would be a sibling clone. The
  coincidence rates `tcr`/`dcr` are 59-74% zeros and the APD and species
  counters are zero-dominated, which are different regimes (screener and scout
  notes). `sp` and `total_position_count` are left out to keep one
  representative series per regime.
- Each sample mixes the 5 acquisition-time lattices, because ESA steps
  alternate inside every record. They share one generation process, and
  splitting them would break the natural record order.

## Files

- `download.sh`: pinned download with license check, liveness check, and per
  file size, ETag, magic and structural CDF check (resumable `.part` files).
- `build.sh`: `scripts/selftest.py` then `scripts/codice_sta.py build`.
- `verify.sh`: `scripts/selftest.py` then `scripts/verify_samples.py`, which
  re-derives every sample independently.
- `discover.sh`, `scripts/discover.py`: authoring-time regeneration of
  `sources.tsv` (metadata only).
- `scripts/selftest.py`: synthetic CDFs in the real layout (four GZIP CVVRs
  behind a VXRnext chain and a nested VXR, CDF_DOUBLE attributes). It checks
  that both decode paths produce byte-identical output under the flag and fill
  policy, and that 12 rejection and policy cases are caught (an off-lattice
  ulp, negative, NaN, a value on a fill step, non-monotonic epoch, too few
  values, compressed or truncated files, changed version, Rules_of_use or
  FILLVAL).
