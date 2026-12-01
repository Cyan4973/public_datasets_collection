# BAM impact-echo concrete waveforms int8 development

## Outcome

Accepted `dataverse_bam_impact_echo_concrete_waveforms_i8`: native 8-bit digitizer codes of impact-echo A-scans recorded by BAM on two concrete reference slabs, "Radarplatte" and "IE Platte". There are two primary series, one per specimen.

There is no impact-echo or civil-engineering acoustic NDT family at any width, locally or downstream. The nearest related modalities are vibration and seismogram waveforms and room impulse responses at 16 and 32 bits. Novelty kind is therefore `new_quantity`. The zlsim breadth verdict is OK.

## Source and rights

- **Radarplatte:** Harvard Dataverse doi:10.7910/DVN/UNOH2U, v1.0, released 2021-12-01 (Aßmann, Bühling, BAM).
  - `data.npy` is datafile 5591869, 34,668,672 B, md5 `bd987637ee4a6f55e5a316c055e3353a`.
- **IE Platte:** doi:10.7910/DVN/EH4E9G, v1.0, released 2022-07-15 (Grotelüschen, Bühling, BAM).
  - `data.npy` is datafile 6360498, 55,115,904 B, md5 `7ad96d614ef7acbb025a1f2ee31472e0`.
- **Auxiliary files:** `X.npy`, `Y.npy`, `index.csv` and the MIRADOR `.mhdr` of each deposit, pinned in `sources.tsv`.
- **Download:** 90.7 MB in total; the per-point CSVs, `.mat` and `.mir` duplicates are skipped.
- **License:** CC0 1.0. The live `latestVersion` JSON of both deposits shows:
  - license `CC0 1.0` with URI `http://creativecommons.org/publicdomain/zero/1.0`;
  - `termsOfUse` and `termsOfAccess` both null;
  - no restricted files.

  `download.sh` re-checks all of this, plus every pinned file id, name, size and MD5.
- **Instrument:** both deposit descriptions state an Olson CTG-2 gauge and an 8-bit NI USB-5132 oscilloscope, with SVTI Echolyst acquisition.

## Shape and conversion

- **Natural record:** one A-scan per grid point, 8,192 samples at 1 MS/s with 20 % pretrigger. The grids are 23×23 and 29×29 at 50 mm spacing.
- **Source format:** NPY v1, `'>f8'`, C order, shapes (23,23,8192) and (29,29,8192), parsed with the standard library only.
- **Lattice:** every value of a kept record satisfies `v = step·(code + offset)`, with step 0.016527423635125164 V/code and offset -0.0392355 codes.
  - The lattice is refitted per series by least squares, and the two fits agree to about 1e-15.
  - Each emitted int8 is `round(v/step - offset)`, checked to 1e-9 codes on every sample.
  - Code 0 is the level nearest 0 V (-0.648 mV).
- **Excluded records:** 10 records sit on a ±1 V lattice (8.369 mV/code): Radarplatte points 69 and 70, and IE Platte points 0-6 and 12. They are excluded by lattice membership under pinned lists, not by content.
  - The screener's "reject the specimen if the gain changes" note assumed each specimen had its own gain. It was based on IE Platte point 0, which is itself an off-gain record.
  - The exclusion meets the rule's intent: one lattice per series, and no rescaling or merging across ranges.
- **Dead-record rule:** fewer than 8 distinct codes, or a mode share above 0.95. No record meets it.

## Accepted output

- Source records validated: 1,370 (529 + 841)
- Excluded off-gain: 10 (2 + 8); excluded dead: 0
- `radarplatte_impact_echo_adc_codes_i8`: 527 samples, 4,317,184 bytes, codes -109..98
  - aggregate SHA-256: `50ad16807e15ad3053bd2140f90efe379693c2d001a17ed5e7d904c75285e667`
- `ie_platte_impact_echo_adc_codes_i8`: 833 samples, 6,823,936 bytes, codes -128..123 (a single -128 sample)
  - aggregate SHA-256: `189f78f61e02cbd9dd92f7757c04ef077f1426815ac3ff97d8dbba4d31e4fae7`
- Total: 1,360 samples, 11,141,120 bytes; every sample is 8,192 values
- Worst lattice residual: 2.842e-14 codes (Radarplatte) and 1.421e-14 codes (IE Platte)

## Judge checks

- **Gate:** `gate.py` passed with no warnings. I ran `verify.sh` myself and it passed:
  - the independent regex/`array('d')` NPY reader confirms every value, the refit and the off-gain lists;
  - MD5s and manifest counts match.
- **Network:** `build.sh` and `verify_samples.py` make no network calls.
- **Independent decode:** I parsed the raw NPY with `struct`.
  - The minimum level step is 0.016527424 V on kept records and 0.008368988 V on records 69, 70, IE 0, 6 and 12.
  - All level differences are integer multiples of the step (deviation ≤ 1.7e-14).
  - My decode matched the sample bytes exactly for 4 records.
- **Bytes:** I checked all 1,360 samples.
  - Median distinct codes per record: 54 and 61. Mode share: 0.12-0.60, so no fill.
  - RMS is about 0.5 codes in the pretrigger and peaks around the trigger.
  - Goertzel spectra show the slab resonances: about 10-11 kHz (Radarplatte); about 16 kHz on intact areas and 1-5 kHz at other points (IE Platte).
  - The histograms show the uneven code widths of a real 8-bit ADC.
  - Adjacent grid points correlate 0.3-0.78 and are not duplicates.
- **Rights:** I re-fetched the Dataverse API JSON live for both DOIs and confirmed the license fields above. No credentials appear in any script.
- **Novelty:** `novelty.py` with both DOIs, both datafile URLs and the distinctive terms finds no match outside this candidate. The type and instrument queries return 0 families.
- **Population:** a live Dataverse search for "USB-5132" returns only these two deposits, so the population is complete.
- **Breadth (zlsim):** OK.
  - IE Platte: nearest is `uci_emg_gestures_i8` at distance 0.098, compression loss 0.0.
  - Radarplatte: nearest is `noaa_cdr_seaice_conc_nh_daily_u8` at 0.107.
  - The EMG compressor handles this material as well as the candidate's own, so the breadth claim is moderate rather than strong.
