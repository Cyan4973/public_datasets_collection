# KAIST rotating-machine microphone sound pressure float64 development

## Outcome

Accepted `mendeley_kaist_scadas_bearing_microphone_sound_pressure_f64`: every acoustic recording in Mendeley Data `ztmf3m7h5x` version 6, the KAIST rotating-machine fault testbed (Jung et al., *Data in Brief* 48:109049, 2023).

This is the first float64 airborne-audio family in the corpus. `pcm_audio` already exists at 8, 16 and 32 bits, including `zenodo_mimii_valve_mic_array_i16` machine sound, so the novelty kind is new content in a known modality. Strict v2 measured breadth as OK. The nearest family is `cloudnet_warsaw_halo_stare_doppler_velocity_intensity_f64`:
- fdist 0.133
- d_bf 0.45
- c_top3 0.70
- not a clone

## Source and rights

- Source: Mendeley Data record `ztmf3m7h5x` v6, DOI 10.17632/ztmf3m7h5x.6, published 2023-02-08.
- Licence: CC BY 4.0, from the public API JSON field `data_licence`. It covers the whole record, including `acoustic.zip`.
- Attribution: the dataset DOI and the Data in Brief article are cited in the manifest, which also records the changes made.
- Access: `public-api/zip/ztmf3m7h5x/download/6` redirects (302) to a presigned S3 URL. Only bytes 0–46,636,962 of the 4,251,933,868-byte zip are fetched (ETag `e0dbfd0f6a9322786a6a5fd04d53d59e-203`). That range is exactly the first member, `acoustic.zip`.
- Checks on the fetched member:
  - inflated size: 47,205,730 bytes
  - CRC-32: `f4b1866b`
  - publisher sha256: `5dd1371ccec00729498e2d151df13593f6400fdced8895481ff6a8a945a5962f`
- Content: laboratory motor and bearing noise with no speech or people.

## Shape and conversion

Each natural record is one MAT v5 file inside `acoustic.zip`, recorded at 0 Nm and 3010 RPM:
- `0Nm_Normal`
- `0Nm_BPFI_03`, `0Nm_BPFI_10`
- `0Nm_BPFO_03`, `0Nm_BPFO_10`

Each file holds one Simcenter Testlab `Signal` struct. Its `y_values.values` field is a real double array [3072000 × 1], stored as miDOUBLE, labelled `Pa` and "Data saved by Test.Lab in MKS". Its `x_values` has increment 1.953125e-05 s, which is 51.2 kHz.

The miDOUBLE payload is copied byte-for-byte to `<stem>.f64`. The time axis and Testlab metadata are not emitted. Every value equals k × (1/40960) Pa exactly, where k is an integer ADC code of about 17–18 bits. The float64 product is the published width, and about 20% of values are float32-exact. Accepted f64 ADC-lattice families follow the same pattern (sniff voltage, OpenScope wheel voltage, uOttawa encoder voltage).

## Accepted output

- Primary samples: 5. This is the whole acoustic scope: the paper's Table 2 says acoustic data exists only at 0 Nm, and the inner zip has exactly 5 members.
- Primary values: 15,360,000
- Primary bytes: 122,880,000
- Sample size: 3,072,000 values (24,576,000 bytes) each, so median = minimum = maximum.

| Recording | RMS (Pa) | min / max (Pa) | Distinct codes |
|---|---|---|---|
| Normal | 0.1476 | −0.876 / 0.757 | 43,267 |
| BPFO 0.3 mm | 0.1410 | −0.754 / 0.753 | 40,338 |
| BPFI 0.3 mm | 0.4184 | −1.695 / 1.725 | 101,701 |
| BPFO 1.0 mm | 0.8953 | −2.550 / 3.055 | 185,805 |
| BPFI 1.0 mm | 1.0250 | −3.274 / 3.308 | 210,804 |

- Download transfer: 46,636,963 bytes. The 4.2 GB vibration and current/temperature members are never fetched.

## Judge checks

- **Gate:** `gate.py` passed with no warnings.
- **Verify:** `verify.sh` passed when I re-ran it. Its self-test passed, it re-derived and byte-compared all 5 samples, and it recomputed min/max from the stored f64.
- **Local build:** `build.sh` reads only the local `acoustic.zip`. No network calls or credentials appear in any script.
- **Contiguous payload:** in two members I found each sample as one contiguous slice at MAT offset 2784, directly after the miDOUBLE tag (9, 24576000), with 4,264 bytes of metadata after it.
- **Value statistics** (stdlib `struct`, all 5 files):
  - every value is on the 1/40960 lattice, gcd(k)=1, and k is uniform mod 8
  - about 20% of values are float32-exact
  - lag-1 autocorrelation is 0.93–0.97, and consecutive repeats are at most 0.02%
  - RMS per 10-s window is flat within each file
  - correlation between files is at most 0.12, so there are no duplicate or shifted recordings
- **Licence:** I opened the downloaded API JSON. CC BY 4.0, DOI, version 6, and the acoustic.zip size and sha256 all match the pins.
- **Novelty:**
  - `novelty.py --terms` matched only the candidate itself.
  - `--type pcm_audio` lists no 64-bit family, and the downstream `le-u64` mirror has no audio.
  - `novelty.py --url` crashes on an unrelated existing manifest URL (ValueError "Invalid IPv6 URL"). That is a tooling bug; I grepped the URL id by hand instead.
- **Known limits:**
  - 5 samples is the soft minimum. It is still the complete acoustic scope of the source, and each record is large.
  - The values are lattice-scaled integers stored by the publisher as double, so a compressor can exploit the lattice.
