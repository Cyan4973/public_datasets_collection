# KAIST rotating-machine testbed: microphone sound pressure (float64)

Airborne sound pressure in pascals from a PCB 378B02 microphone next to bearing
housing A of the KAIST rotating-machine fault testbed. A Siemens SCADAS Mobile
5PM50 digitized it at 51.2 kHz and Simcenter Testlab exported it as a MATLAB v5
`Signal` struct. Source: Mendeley Data `ztmf3m7h5x` version 6 (Jung et al.,
*Data in Brief* 48:109049, 2023), CC BY 4.0.

## Scope

All 5 acoustic recordings in the record. The article (Table 2) states that
acoustic data exist only at 0 Nm load (the air-cooled brake adds noise), 3010
RPM, 60 s at 51.2 kHz:

| sample | bearing state |
|---|---|
| `0Nm_Normal.f64` | healthy |
| `0Nm_BPFI_03.f64`, `0Nm_BPFI_10.f64` | inner-race defect 0.3 / 1.0 mm |
| `0Nm_BPFO_03.f64`, `0Nm_BPFO_10.f64` | outer-race defect 0.3 / 1.0 mm |

Each sample has 3,072,000 float64 values (24,576,000 bytes). The total is
122,880,000 bytes. Five samples is the soft minimum, and it is the whole
documented source scope. Vibration, temperature and motor-current data (other
instruments and units, 4.2 GB) are neither fetched nor collected.

## Access

The per-file `public-files` URLs are behind a Cloudflare challenge. The only
anonymous path is the whole-dataset zip: `public-api/zip/ztmf3m7h5x/download/6`
redirects (302) to a presigned S3 URL that expires after about 300 s.
`acoustic.zip` is the first member of that 4.25 GB zip. It consists of a
172-byte local header at offset 0, then 46,636,775 deflated bytes, then a
16-byte data descriptor. `download.sh` therefore fetches only bytes
0–46,636,962. Each attempt re-resolves the redirect, resumes the `.part` file
with an explicit range, and checks the 206 status, Content-Range and ETag. The
script then inflates the member with raw deflate and checks it against the
data-descriptor CRC/sizes and the publisher sha256 (`5dd1371c…`, from the API
JSON). Finally it deletes the byte prefix and validates the inner zip: every
member must be a MAT v5 file with a valid CRC.

## Decode

Each MAT file (PCWIN, uncompressed `miMATRIX`) holds one variable, `Signal`,
with this structure:

- `x_values`: `start_value`, `increment` = 1.953125e-05 s, and
  `number_of_values` = 3,072,000 (an `miINT32` small element), plus `quantity`
- `y_values`:
  - `values`: double [3072000 × 1], stored as `miDOUBLE`
  - `quantity`
- `function_record`

`scripts/kaist_mic.py` walks the element tree, which includes small-data-element
tags, padding, nested struct field-name arrays and struct arrays. It writes
`y_values.values` byte-for-byte as little-endian float64. The time axis is
implicit and is not emitted.

Every value equals `round(x*40960) * (1/40960)` exactly. These are integer ADC
codes times 2.44140625e-05 Pa, computed in double. The build fails if any value
is off this lattice. The float64 product is the published payload; most values
are not float32-exact.

## Verification

`verify.sh` uses its own zip local-header walker, which checks the entry count
against the EOCD record, and its own path-following MAT reader. It then:

- byte-compares every sample against the re-derived values and checks the
  lattice
- requires ≥ 1000 distinct codes, a mode share ≤ 5%, RMS in [0.005, 50] Pa and
  ≥ 50% consecutive value changes
- rejects duplicate payloads and stray files
- recomputes index min/max from the stored float64 and checks the manifest
  totals

## Notes

- Nearest local families by type: the f64 ADC-lattice recordings
  (`dandi_000217_findley_mouse_sniff_sensor_voltage_f64`,
  `dandi_allen_openscope_npx_running_wheel_encoder_voltage_f64`,
  `mendeley_uottawa_bearing_varspeed_encoder_pulse_voltage_f64`). In the local
  corpus, all existing `pcm_audio` families are 8, 16 or 32 bit.
- Early Strict v2 probe, run on 986,449 values from the first file: verdict OK.
  The nearest family was globalcmt moment tensor f64 (fdist 0.072, d_bf 0.17,
  c_top3 0.25, not a clone). Production gap was +9.2%.
