# NASA PCoE IGBT aging collector-emitter voltage float64 development

## Outcome

Accepted `nasa_pcoe_igbt_aging_collector_emitter_voltage_transient_f64`. It holds the high-speed oscilloscope collector-emitter voltage captures of IRG4BC30K IGBTs, aged by thermal overstress with a square-wave gate signal. The source is the NASA Ames Prognostics Center of Excellence (PCoE) IGBT Accelerated Aging data set.

This is the first power-semiconductor switching-transient family in the corpus, from a new source (NASA PCoE). Oscilloscope traces already exist at 8 and 16 bits, and float64 scope V/I waveforms exist in `princeton_magnet_ferrite_single_cycle_vi_f64`. So the modality is not new; the source and the quantity are. The only IGBT-related family, `mendeley_sns_hvcm_ccl_pulse_waveforms_f32`, is a 32-bit klystron-modulator phase-leg current from a different rig.

## Source and rights

- Landing page: https://data.nasa.gov/dataset/insulated-gate-bipolar-transistor-igbt-accelerated-aging
- Archive: `https://data.nasa.gov/docs/legacy/IGBTAgingData_04022009.zip`, which redirects (302) to a presigned S3 URL.
- Bytes: 240,501,751
- MD5: `15738d57066f22be0e511a8aebafd15e`, equal to the single-part S3 ETag
- SHA-256: `77cc930c68d7674e694b4aa4f33b94e854bb66b147deb170d0131662f176c2e0`
- The ten used MAT members are pinned by compressed size, inflated size and CRC32.
- License: U.S. Government Works (`https://www.usa.gov/government-works`). The data.nasa.gov DCAT `license` field and the JSON-LD `schema:license` both declare it, on the record that lists exactly this zip (accessLevel public, publisher PCoE). `download.sh` re-checks the license URL, the zip link and the PCoE identity on the landing page on every run.
- Citation: J. Celaya, P. Wysocki, K. Goebel, "IGBT Accelerated Aging Data Set", NASA Prognostics Data Repository.

## Shape and conversion

Each aging MAT v5 file holds one struct `measurement`. Its field `transient` is a 1×N struct array, and each element is one oscilloscope capture. `timeDomain.collectorEmitterVoltage` is a 1×125000 real miDOUBLE array. A pure-stdlib streaming MAT v5 reader (`scripts/matv5.py`, self-tested on synthetic files) reads each member out of the zip and inflates the miCOMPRESSED variable incrementally. The 1,000,000-byte little-endian payload is copied bit-exactly, one file per capture.

Selection:
- `dt == 1.6e-08` exactly, which holds for 677 of 694 captures. 15 captures at 8 ns and 2 at 4 ns are excluded, mostly the first capture of each run and all captures of the three check runs.
- All values finite.
- At least 8 distinct values and a top-value share of at most 0.90. This removes 14 fully constant captures from the failed `Device2b`.
- Byte-identical repeats of an earlier kept capture are dropped (16).

Excluded files:
- `20080429T135531.mat`: DC gate regime.
- `april22nd-23rd…A17.mat`: different device lot, 100k-point captures.
- SMU CSV curves.

Gate, gate-emitter and current channels are not emitted.

## Accepted output

- Captures seen: 694; excluded: 17 with another dt, 14 constant, 16 duplicates.
- Primary samples: 647 (Device 2: 152, Device 3: 146, Device 4: 250, Device 5: 99)
- Primary values: 80,875,000
- Primary bytes: 647,000,000
- Values per sample: 125,000 (every sample; 2 ms at 16 ns, two 1 kHz PWM periods)
- Value range: 1.1715003264 to 7.5162498176 V
- Distinct levels per capture: 9 to 95 (median 37)
- Strict v2: OK. Best depth-3 ratio is 42.95× (`zl.range_pack`), gap_pct +2.24. The nearest family is `usgs_nwis_ph_daily:usgs_ph_f64` at fdist 0.207. No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- I ran `gate.py`: PASS, no warnings.
- I ran `verify.sh`: exit 0. It reported samples=647, values=80,875,000, bytes=647,000,000 and source_duplicates_skipped=16, with every sample byte-compared to the re-derived source array.
- `selftest_matv5.py` passed from a scratch directory.
- `build.sh`, `verify.sh` and the Python scripts make no network calls and carry no credentials.
- I scanned all 647 samples with stdlib `array`/`struct`:
  - Only 35,525 values (0.04%) are float32-exact, and none are whole-number codes. Float64 is the stored width, so this does not repeat the WMAP/NAMSS hollow-width or GDP/IMAP float32-widening rejections.
  - The minimum lattice step per capture is 1/64, 1/32, 1/16 or 5/32 V (47/380/144/76 captures). The step changes with the scope's vertical scale inside runs, while every member covers the same 1.2–7.5 V range: one generation process.
- Edge detection on 6 captures: rising edges every ~62,500 samples (1 ms), with the low-Vce (on) state ~41% of each period. This matches the 1 kHz, 40% duty gate and confirms dt = 16 ns, not the 8 ns of the card.
- Every degenerate exclusion has distinct=1. The 8-level floor removes no capture with content.
- Consecutive kept captures share a median of 44% of values position by position (maximum 82%): repeated measurement of a quantized waveform, not near-duplication.
- Rights: I read `landing_page.html` as fetched today and confirmed the `license` and `schema:license` value `https://www.usa.gov/government-works` on this dataset's record. This differs from the N-CMAPSS screen-out, which had no license field.
- Novelty:
  - `novelty.py --terms` matched no recipe, registry, ledger or downstream entry from this source.
  - The breadth-key query found 0 same type, instrument or archive.
  - `--url` crashes in the tool ('Invalid IPv6 URL' from some manifest), so I grepped manifests: no datasets/ recipe references `docs/legacy` or `IGBTAging`.
- Nit, not blocking: `download.sh` leaves `ZIP_SHA256` empty, so the SHA-256 is logged (and matches the manifest pin) but is not enforced. MD5, size and member CRC32 are enforced.
