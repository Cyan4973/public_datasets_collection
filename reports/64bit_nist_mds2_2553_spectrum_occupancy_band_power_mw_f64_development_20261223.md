# NIST mds2-2553 spectrum-occupancy raw band power float64 development

## Outcome

Accepted `nist_mds2_2553_spectrum_occupancy_band_power_mw_f64` from the NIST Public Data Repository record mds2-2553 v1.0.0, *Distributed Sensing of Radio Spectrum Occupancy Amid COVID-19* (NIST CTL, DOI 10.18434/mds2-2553).

The family is ms-resolution terrestrial RF channel-power telemetry from swept spectrum-occupancy sensors. Related radio material is already in the corpus, but none of it is this quantity:
- local: OVRO-LWA radio dynamic spectrum and HamSCI WWV Doppler, both f64;
- downstream: GNSS signal strength (f64) and NB-IoT/LoRa/CSI IQ captures.

It is therefore labelled `new_quantity`, not `new_modality`.

## Source and rights

- Source: `https://data.nist.gov/od/ds/ark:/88434/mds2-2553/time%20series/<site>.tar.gz` for sites 00-12 and hospital.
  - The whole archives total 109.35 GB and range from 10.2 MB to 20.2 GB.
  - Only leading byte ranges are fetched: HTTP 206, 8 MiB steps, 8-48 MiB per site, 226,492,416 bytes in total.
- Pins (`pins.tsv`): whole-archive size and SHA-256 (cross-checked against the live PDR record), first-member name and size, realized prefix length, prefix SHA-256 and member-CSV SHA-256 for all 14 sites.
- README.txt is pinned (7,287 bytes, SHA-256 `450d07d7…a39aa`). `download.sh` greps it for the raw "offset calibration … but not corrected to remove noise" definition.
- License: the PDR record declares `https://www.nist.gov/open/license`.
  - Non-SRD NIST data are not subject to US copyright (17 U.S.C. 105).
  - The page grants a non-exclusive, irrevocable right to publish and to prepare derivative works.
  - Attribution is requested and carried in the manifest citation.
  - `download.sh` re-checks license, version 1.0.0 and accessLevel `public` on every run.
- Safety: sites are identified only by a two-digit number or `hospital`. The data are channel power and timestamps only, with no personal data.

## Shape and conversion

- **Natural record:** one daily sensor CSV (`<site> <creation timestamp>.csv`), i.e. one tar member.
  - The sample is the first member in tar order of each site archive. This is a deterministic rule; tar order is not chronological.
  - Realized spans run from 0.7 h to 24 h. Most files end at a collection restart.
- **Table:**
  - Columns are `Time,Frequency,Sweep` followed by 210 bin labels on the 0.195 + 0.0005·i s grid.
  - Each row is one dwell window at one of 21 band centres: cellular 702-888 MHz, 2.41-2.7 GHz and 5.17-5.8 GHz.
- **Conversion:** `float()` on the 210 power cells, written as little-endian IEEE-754 binary64 in file order.
  - Time, Frequency and Sweep are validated but not emitted.
  - The `time series - denoised`, histogram, occupancy, network-profiling and source-code components are not used.
- **Missing-value policy:** a blank, NaN, infinite, zero or negative cell, a short row, or an incomplete member is fatal in both build and verify. None occurred.
- **Width:** the source is `%.3g` decimal text, about 10 bits of information per value.
  - 0% of values are exactly representable as f32.
  - binary64 is the conventional faithful parse, as in the accepted decimal-text f64 families such as the GWAS 4-significant-digit p-values.

## Accepted output

- Primary series: `band_power_mw_f64` (float, 64-bit, ieee754, little-endian)
- Samples: 14
- Values: 96,138,000 (457,800 dwell-window rows × 210 bins)
- Bytes: 769,104,000
- Sample sizes:
  - minimum: 1,111,320 values (site 12, 43 min)
  - median: 3,949,155 values
  - maximum: 27,615,420 values (site 03, 24 h)
- Value range: 2.62e-10 mW (hospital) to 1.22e-2 mW (site 06)
- Per-sample statistics:
  - distinct values: 2,790-5,622
  - mode share: 0.33-0.98%
  - adjacent-repeat fraction: 1.7-3.0%
- Strict v2: **OK**
  - best_bf 8.19, top op `zl.tokenize_numeric_sorted`, gap +0.2%
  - nearest family: `local:household_power_uci:power_global_active`, fdist 0.298
  - no redundant series, no sibling clones, no fill or interleave warnings

## Caveats

- **Uneven sample sizes:** site 03 holds 29% of the values. Samples are kept whole (collect, don't prepare).
- **Sample count:** 14 is below the ~20 guidance. The site population is exhausted, and a second member per site would exceed the 1 GB cap. The accepted precedent is `usgs_nshm2023r2_conus_hazard_curve_afe_f64` (12 files).
- **Hospital noise floor:** the hospital sensor's floor is about 20 dB below the residential sensors: 3-4e-10 mW against about 1e-8 mW in the quiet bands. The unit and the decimal lattice are the same.
- **Row order:** consecutive rows are separate dwell windows, often at different band centres. Timestamps have a few small backward steps per file (5-133). Time is not emitted.
- **Documentation errors:** the README and the manifest resource notes state that the archives total "129 GB". The PDR record sums to 109.35 GB. This does not affect the payload; `pins.tsv` carries the correct per-archive sizes.

## Judge checks

- **Gate:** `gate.py` PASS, no warnings.
- **verify.sh:** I ran it myself; exit 0.
  - selftest_ok, then all 14 sites re-derived with gzip + tarfile (stream mode) + csv.reader, a path independent of build's zlib + ustar parser.
  - Every sample SHA-256 was reproduced, all statistics were recomputed, and the result was `verify_ok samples=14 bytes=769104000`.
- **Local-only build:** `build.sh`, `verify.sh` and `scripts/spectrum.py` contain no network or subprocess calls and no credentials. Build checks the prefix and member hashes against `pins.tsv`.
- **Bytes:**
  - I decoded sites 00, 03, 06, 12 and hospital with `struct`; the bit patterns are binary64.
  - I parsed the first 3,000 CSV rows of sites 12, 03 and hospital myself; the sample bytes equal `float(token)` exactly.
  - In the inspected values, %.3g round-trip is 100% and f32-exact is 0%.
  - Per-band medians are physically plausible: active cellular downlinks against quiet 5 GHz channels at the sensor floor.
  - Log-domain correlation is 0.83-0.99 at lag 1 and about 0 at lag 210.
  - There is no saturation, and no row is constant.
- **Rights:** the local PDR record has license = `https://www.nist.gov/open/license`, accessLevel public, version 1.0.0. I opened the license page and confirmed the non-SRD 17 U.S.C. 105 terms.
- **Novelty:**
  - `novelty.py --terms` and `--type/--instrument/--archive` found no matches.
  - `--url` crashes on a malformed URL in an existing recipe, so I grepped the manifests, registry and ledger directly. mds2-2553 appears only in this staging recipe.
  - The downstream `numeric_datasets` and `transformer/source_data` contain no RF channel-power family.
