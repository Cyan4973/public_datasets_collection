# MOSAiC ASFS Metek sonic vertical wind float64: development report

## Outcome

Accepted `arcticdata_mosaic_asfs_metek_sonic_vertical_wind_f64`. It holds whole-day 20 Hz vertical wind `w` (`metek_z`, m/s) measured by the Metek uSonic-3 Cage MP sonic anemometers on the three NOAA PSL / CIRES Atmospheric Surface Flux Stations (ASFS30, ASFS40, ASFS50). The stations were on drifting central-Arctic sea ice during MOSAiC, Oct 2019 to Oct 2020.

This is the corpus's first raw sonic-anemometer wind family at any width.
- It differs from the accepted `arcticdata_mosaic_datahawk2_uas_800hz_pitot_airspeed_f64`, which shares the archive but uses a different platform, instrument and quantity.
- It differs from `tern_ozflux_l3_eddy_covariance_fluxes_f64`, which holds 30-minute derived fluxes rather than raw wind.
- It differs from `icos_chdav_ec_raw_li7200_co2_dry_20hz_f32`, a raw 20 Hz gas concentration.

## Source and rights

- Source: NSF Arctic Data Center, Level-1 Raw packages doi:10.18739/A20C4SM1J (ASFS30), doi:10.18739/A2CJ87M7G (ASFS40) and doi:10.18739/A2445HD46 (ASFS50).
- Package EMLs are pinned by size and SHA-256:
  - 785,824 B, `f936a83c…`
  - 427,508 B, `e4422761…`
  - 657,598 B, `65227baf…`
- License: CC0 1.0. All three EML `intellectualRights` read: "This work is dedicated to the public domain under the Creative Commons Universal 1.0 Public Domain Dedication." Every pinned data object is listed in its package (Solr `isDocumentedBy`) with a matching identifier, size and SHA-256, and is not obsoleted.
- Download: 566,915,558 bytes of explicit HTTP range GETs, 3–5 per file, plus about 2.2 MB of EML and Solr metadata. Only the HDF5 structures and compressed chunks of `metek_z` are fetched from the roughly 100 MB files.

## Shape and conversion

- Natural record: one complete Level-1 fast file `mosasfsNNfast.level1.YYYYMMDD.000000.nc`. The `metek_z` 1-D array is emitted whole and in stored order.
- Selection:
  - Fast files larger than 60 MB are kept (228 / 140 / 229 per station), with 16 evenly spaced targets per station.
  - A target is replaced by the nearest unused day if more than 2% of its compressed chunks are smaller than 1 KB (sonic off) or if its layout deviates. Two first-day targets were replaced this way.
  - The selection is pinned in `days.tsv`.
- Decode, by a pure-stdlib HDF5 reader (`scripts/hdf5lite.py`), which self-tests on synthetic HDF5 at every run:
  - superblock v0
  - v2 object headers
  - root-group dense link storage (fractal heap plus v2 B-tree name index, with lookup3 hash checks)
  - v1 chunk B-tree
  - per-chunk zlib inflate, then 8-byte unshuffle, then trim to `len(time)`
  - the stored IEEE-754 binary64 LE doubles are written unchanged
- Per-day layout checks: `long_name='wind velocity in z'`, `units='m/s'`, `missing_value=-9999`, a Metek instrument, f64 LE, dims equal to `time`, 512-element chunks, shuffle(8)+deflate, every chunk at offset k*512 with filter mask 0.
- Excluded: `metek_x` and `metek_y` (symmetric siblings), `metek_T`, status integers, Licor gas variables, the 1-min slow files, and the Met City tower package.

## Accepted output

- Series: `asfs_metek_z_20hz_f64` (primary, native float64 LE)
- Samples: 48 (16 per station)
- Primary values: 81,708,720
- Primary bytes: 653,669,760
- Minimum sample: 1,119,011 values (ASFS50 2020-04-28, a short natural file)
- Median sample: 1,720,685 values
- Maximum sample: 1,728,000 values (ASFS30 2020-08-15)
- Fill (`-9999`): 64,486 values, 0.079% overall, at most 0.89% in one day (cap 5%)
- Glitches (`|w| > 30 m/s`, kept as stored): 6,049, at most 505 in one day (cap 1%). Non-finite values: 0.
- Sonic height attribute: 3.3 m on 2 days, 3.8 m on 46 days
- Strict v2: OK.
  - best_bf 6.17, top op `zl.tokenize_numeric_sorted`, gap_pct -2.43
  - nearest `tr_train:gia_stress_s12_f64`: fdist 0.164, d_bf 1.43, best_bf 25.7
  - no redundant, sibling, fill or interleave warnings

## Judge checks

- **Gate.** `gate.py` passes with no warnings.
- **Verify.** I ran `verify.sh` myself: exit 0, `verify_ok samples=48 values=81708720 bytes=653669760`. Each sample was re-decoded along the independent streaming-zlib plus per-element-gather path and byte-compared. build.sh reads only local ranges; no network calls and no credentials appear in build, verify or the scripts.
- **Bytes**, checked with stdlib `struct` on 6 samples, plus aggregate scans of all 48:
  - Values are a 0.001 m/s decimal lattice: 99.99–100% are within 1e-6 of k/1000, about 75% equal `round(v,3)`, and about 0.8% are float32-exact. Float64 is the source's native stored width, not a widening.
  - Plausible std is 0.10–1.17 m/s and mean 0.08–0.84 m/s, the uncorrected tilt offset expected for raw w.
  - Lag-1 autocorrelation is 0.88–0.99 (lag 20: 0.20–0.74), consistent with genuine turbulence.
  - No duplicate prefixes; all sample digests are unique.
- **Glitches.**
  - Out-of-range values are isolated singletons in otherwise smooth series, at arbitrary positions within chunks. A decode misalignment would corrupt whole 512-element chunks instead.
  - They look like field-shift leaks in the raw logger: winter values of -20 to -26 track air temperature in °C, and values of 313–330 match speed of sound.
  - They are a property of the Level-1 source and are kept, counted and capped.
- **Documentation inaccuracy (non-blocking, worth a later edit).** The manifest `semantic_meaning` and the README say that "about every 100th record (index ≡ 99 mod 100) is a -9999 singleton or a non-wind value". Measured over all 48 samples, that phase holds 4,544 of 64,486 fills (7%) and 1,014 of 6,049 glitches (17%). So anomalies are enriched at that phase, but about 99.3% of those positions are ordinary wind values.
- **Rights.** I read all three pinned EMLs; their SHA-256 values match. The CC0 sentence, the package titles and the `metek_z` documentation are present in each. The `listing_ok` logs confirm every pinned object is in its package.
- **Novelty.**
  - `novelty.py --url` on the DOIs and the metacat host: no hits.
  - `novelty.py --terms` on metek, asfs, sonic, anemometer, uSonic and 'vertical wind': only unrelated substring hits and the OzFlux derived fluxes.
  - `novelty.py --type/--instrument/--archive`: 0 / 0 / 1 (the DataHawk2 pitot recipe).
  - Labelled `new_quantity`, not `new_modality`, because raw 20 Hz eddy-covariance (ICOS CO2 f32) and turbulence-airspeed (DataHawk2 f64) families exist nearby.
- **Homogeneity.** One quantity, one instrument model, one cadence, one lattice, and one generation process and file layout across three identical stations.
