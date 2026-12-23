# Allen OpenScope Neuropixels running-wheel encoder signal voltage float64 development

## Outcome

Accepted `dandi_allen_openscope_npx_running_wheel_encoder_voltage_f64`.

Each value is the raw analog output voltage of the single-turn absolute rotary encoder on the head-fixed mouse's running wheel. The rig is the Allen Institute OpenScope Neuropixels platform, and its NI DAQ samples the voltage once per ~60 Hz stimulus frame.

The signal is a 0–5 V sawtooth that wraps once per wheel revolution and runs backward when the wheel turns backward. When the mouse is still it sits at a fixed level with analog jitter of a few ADC codes.

This is a new quantity in the behavioural-sensor modality. The nearest local family, `ibl_bwm_wheel_encoder_position_rad_f64`, is an unwrapped cumulative quadrature-tick angle in radians. It is a different generation process and representation, and Strict v2 does not place it among the 10 nearest families.

## Source and rights

- **DANDI:000253, "Allen Institute Openscope - Global/Local Oddball project".**
  - Published immutable version `0.240923.1441`: 98 assets, 14 mice.
  - All 14 `*_ogen.nwb` session files are used. The 84 `*_probe-N_ecephys.nwb` LFP files carry no wheel data.
- **DANDI:001191, "Allen Institute Openscope - Loop project".**
  - Published immutable version `0.260624.2038`: 14 assets, 14 mice.
  - All 14 `*_ecephys.nwb` files are used. In these files the series is named `running_wheel_signal_voltage_new`.
- **License.** Both version records declare `"license": ["spdx:CC-BY-4.0"]` with access `dandi:OpenAccess`, and every used asset is OpenAccess. `download.sh` re-validates both on every run. Both citations are kept verbatim in the manifest.
- **Pins.** Each of the 28 assets is pinned in `sessions.tsv` by:
  - asset id, path, subject and session id;
  - blob id and size;
  - DANDI etag and sha2-256;
  - N and the byte addresses of the data and timestamps.

## Shape and conversion

One sample is one complete recording session: the entire `/acquisition/running_wheel_signal_voltage[_new]/data` dataset of one NWB file.

**Source format.** The dataset is contiguous and unfiltered H5T_IEEE_F64LE, with unit `V`, conversion 1.0, offset 0.0 and resolution −1.0.

**Locating the data.** A pure standard-library HDF5 reader (copied from the accepted `dandi_000678` recipe) walks the superblock-v0 symbol-table groups over cached 4 KiB byte ranges:
- 333 metadata blocks were fetched in total;
- the series must have `neurodata_type` TimeSeries and exactly the members `data` and `timestamps`;
- `timestamps` must be a soft link to `/acquisition/raw_running_wheel_rotation[_new]/timestamps`.

**Fetching.** The exact span `[data_address, data_address + 8N)` is range-fetched. Every response must carry the pinned Content-Range total and ETag. The bytes are written unchanged as the sample.

**Timestamps.** The rotation timestamps are fetched only to validate the frame clock: finite, strictly increasing, median step 16.68 ms. They are not emitted.

**Not emitted:** the supply-voltage rail, raw rotation data, running speed and LFP.

Float64 is the archive's native dtype. Values are affine images of ADC codes with a non-dyadic step, so a float32 rewrite would not be lossless, and re-encoding them as integer codes would be a local numericization.

## Accepted output

- Samples: 28 (14 from 000253, 14 from 001191)
- Primary values: 11,989,080
- Primary bytes: 95,912,640
- Values per sample:
  - 401,280 for 000253 sub-621890;
  - 414,120 for the other 13 sessions of 000253;
  - 443,160 for each 001191 session.
- Median sample: 428,640 values
- Range: 0.007177–4.991905 V
- Lattice: v = (k + 0.5622021) × 0.0012903775 V, with integer codes k from 5 to 3,868
- Distinct values per session: 3,265–3,861
- Largest share held by a single value in any session: 1.22%
- Float32-exact share: 0.14–0.78%
- Consecutive exact repeats: 0.10–18.2% of frames
- Wraps per session: 2–9,385
- Long frame steps (more than 25 ms) across all sessions: 242
- Download: 193.7 MB of byte ranges, out of 279 GB of source files
- Aggregate SHA-256: `a16a7c93f4c83343474699fbeea83bbfeab900de225011db1387067a9ecb73c9`
- Strict v2: STRONG.
  - Nearest family: `usgs_nwis_water_temperature_daily` at fdist 0.704.
  - Best bruteforce ratio 12.30 against production 10.59, a gap of −12.3%. Top operation `zl.tokenize_numeric_sorted`.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate.** `gate.py` passed with no warnings.
- **verify.sh**, run by me:
  - the self-test passed, including rejection of the 25 corrupted variants;
  - the independent HDF5 walk matched every pin;
  - all 28 samples are byte-identical to their source spans;
  - the aggregate hash was reproduced.
- **Build path.** `build.sh` and the Python scripts make no network calls; only `download.sh` uses curl. `download.latest.log` is newer than every script edit.
- **Reader.** The HDF5 reader is code-identical to the accepted `dandi_000678` copy.
- **Bytes**, decoded independently with `struct` in /tmp/autocollect:
  - lattice membership and the float32-exact shares confirmed;
  - running sessions are smooth ramps (most steps 11–500 codes) with wraps;
  - stationary-dominated sessions show balanced jitter with a per-120-frame-window standard deviation of 1.5–3.8 codes.

  Correction to the recipe documentation: the manifest and README call this "one-code jitter". The measured jitter is several codes. This affects no acceptance criterion.
- **Duplication.** No identical non-constant 512-value window occurs in two sessions.
- **Rights.** I re-fetched both live DANDI version records: CC-BY-4.0, OpenAccess. A grep for credentials found none.
- **Novelty.** `novelty.py` (URLs, terms, type, instrument, archive, vocabulary) found no prior use of 000253 or 001191 and no other analog wheel-encoder voltage family at any width.
- **Exclusions checked.** 000021 is correctly excluded, because its source files already feed `dandi_000021_allen_npx_unit_spike_times_f64`. Other OpenScope dandisets were excluded as a different lattice regime.
- **Sample count.** 28 is the whole natural population of the two pinned versions, which is acceptable under the sample-count guidance. The 96 MB of output matches the ~100 MB downstream sub-sample.
