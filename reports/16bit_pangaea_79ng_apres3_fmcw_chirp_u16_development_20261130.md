# PANGAEA 79N Glacier ApRES3 FMCW deramped chirp uint16 development

## Outcome

Accepted `pangaea_79ng_apres3_fmcw_chirp_u16`: the raw deramped (beat-frequency) signal of the autonomous phase-sensitive radio-echo sounder (ApRES, BAS/UCL design). The instrument sits at site ApRES3 on the floating tongue of 79°N Glacier, NE Greenland. One sample is one radar burst: 20 consecutive 1 s chirps sweeping 200-400 MHz, each sampled 40,000 times at 40 kHz by a 16-bit ADC. The values are stored as native little-endian unsigned offset-binary codes.

The corpus already has 16-bit FMCW raw-ADC material: `zenodo_m3d_iwr6843_radar_adc_i16` (TI 60 GHz mm-wave signed I/Q, indoor human motion). It also has impulse GPR radargrams and SHARAD radar-sounder echoes. This recipe is a new source and instrument line: a ground-based ice-penetrating, phase-sensitive FMCW sounder recording a real single channel. It is not a new modality. The novelty kind is therefore new_source.

## Source and rights

- Dataset: PANGAEA 972062, Zeising, Steinhage, Neckel, Humbert (2024), supplement to Zeising et al. (2024), The Cryosphere 18, 1333-1357.
- Archive: `https://download.pangaea.de/dataset/972062/files/79NG_ApRES3_2018_2020.zip`.
  - 3,954,445,615 B, ETag `"66cede68-ebb40d2f"`.
  - 2,812 central-directory entries (2,810 `DATA*.DAT` bursts).
  - The central directory (345,839 B at offset 3,954,099,754) is pinned at SHA-256 `45bb12589d4ec442ee156a6b8d3d083d3c83b1b89d09864e1eef92b5935a33cb`.
  - The archive is served from tape. `download.sh` waits on HTTP 503 and honours Retry-After.
- License: CC-BY-4.0.
  - The record's textfile metadata states `License: Creative Commons Attribution 4.0 International (CC-BY-4.0)`.
  - It says single files are downloadable by appending the filename. Only the allfiles bundles need a login, and they are not used.
  - `download.sh` re-checks the license line and the folder description ("6 hours and 20 chirps") on every run.

## Shape and conversion

- Each pinned member is fetched by an exact byte range: local header, DEFLATE data and data descriptor.
  - Every response must be 206 with the exact Content-Range and the pinned ETag.
  - Each member is inflated with raw DEFLATE (wbits -15) and checked against its central-directory size and CRC-32.
- Burst layout: CRLF, `*** Burst Header ***`, key=value lines, `*** End Header ***` CRLF, then NSubBursts × nAttenuators × N_ADC_SAMPLES × 2 body bytes, then CRLF. The body length comes from the header.
- A burst is kept only if its header matches the pinned configuration exactly:
  - SW 102.7, 20 sub-bursts, Average 0, 40,000 samples;
  - Attenuator1 27 dB, AFGain −14;
  - Tx/Rx antennas, 200-400 MHz sweep with 5 kHz steps and 25 µs, DDS registers Reg00-Reg0E.
- Body bytes are written unchanged, chirp-major `[20, 40000]`. There is no scaling (volts = code/2^16·2.5−1.25 is documentation only), averaging or reordering.
- Scope:
  - The 920 early bursts of the same zip recorded at Attenuator1 16 dB (2018-07-28 to 2019-03-15 03:37) are excluded as a different gain regime.
  - Of the 1,890 bursts at 27 dB, every 10th by timestamp is kept.
  - The other folders (2 h / 15 min intervals, 100-chirp campaign, later periods) are not used.

## Accepted output

- Members fetched: 189. Range bytes: 257,196,991.
- Bursts per member: 1 in all 189. Bursts skipped (config, truncation, degeneracy): 0.
- Primary samples: 189, each 800,000 values / 1,600,000 bytes.
- Primary values: 151,200,000. Primary bytes: 302,400,000.
- Time span: 2019-03-15 09:37:10 to 2020-06-25 17:57:09, one burst about every 2.5 days.
- Global code range: 20,184-45,818. Distinct values per sample: min 2,388, median 10,085, max 25,635.
- All 189 SHA-256 values are distinct.
- zlsim: verdict OK. The nearest family is `downstream:material_displacement_u16` at feature distance 0.0614, compression loss 0.2187.

## Judge checks

- `gate.py` PASS with no warnings. I ran `verify.sh` myself: it passed in 30 s, re-deriving all 189 samples byte for byte with independent parser code. `build.sh` reads only the local ranges and `members.tsv`.
- Byte provenance: I inflated `DATA2019-09-05-2339` by hand. The header is 1,030 B, followed by the 1,600,000-B body and a trailing `\r\n`. The sample file is byte-equal to the body. The scout's probe minimum of 2573 (0x0A0D) was that CRLF read as uint16, and it is correctly excluded.
- Value semantics:
  - Per-sample means are about 33,100-33,220 (offset-binary mid-scale).
  - Native-order lag-1 mean |Δ| is 30-405; the byte-swapped reading gives 12.6k-21.9k, which confirms word alignment.
  - Chirp boundaries fall exactly at multiples of 40,000.
  - The 20 chirps in a burst repeat the same echo (rms(c0−c1) of 14-23 codes against a signal rms of 334-4,448). This is the instrument's native stacking design.
  - Bursts 2.5 days apart are not near-duplicates: rms(a−b) is about equal to the signal rms.
  - Modal fraction is at most 0.17%, so there is no fill.
- Homogeneity:
  - Attenuator1 `27,0,0,0` and AFGain `-14,-4,-4,-4` are constant across all 189 index rows.
  - Amplitude follows a smooth annual cycle under identical settings. Monthly median distinct codes run from 20-25k in March-April 2019, down to 2.8k in August, back up to 13-18k in winter, and down to 3.5k in June 2020.
  - This tracks the housekeeping temperature: Temp1 wraps to ~480-509 when below 0 °C and reads 8-17 °C in summer. It is consistent with surface-melt attenuation, so it is natural variation of one quantity, not a regime mix.
- Rights: I read the downloaded textfile and re-fetched it live; the license line is present. A live 1-byte range GET returned 206 with the pinned ETag and size. No credentials in any script. GPSon=0 and Latitude/Longitude are 0, so there is no personal data.
- Novelty:
  - `novelty.py --url` for both resource URLs matches only this staging recipe, plus an unrelated same-host PANGAEA recipe.
  - The terms ApRES/phase-sensitive/deramped/Zeising/972062 have no other hits.
  - The type, instrument and archive keys have 0 hits each.
  - The vocabulary's `fmcw_radar_adc` (M3D TI mm-wave) is why the label is new_source rather than the card's new_modality.
