# UORED-VAFCLS bearing microphone voltage float64 development

## Outcome

Accepted `mendeley_uored_bearing_microphone_acoustic_voltage_lattice_f64`. It collects the drive-end bearing microphone channel of the University of Ottawa constant-load, constant-speed rolling-element bearing fault dataset (UORED-VAFCLS).

This is the second 64-bit `pcm_audio` family. The first is `mendeley_kaist_scadas_bearing_microphone_sound_pressure_f64`, which comes from a different rig, microphone (PCB 378B02) and DAQ (Siemens SCADAS), and sits on a near-dyadic Pa lattice. This recipe instead stores decimal-rounded (6 dp), non-dyadic, 0% float32-exact doubles on a 16-bit NI ADC lattice. The two are far apart in Strict v2 (fdist 0.65).

The same lab's accepted recipes use other deposits and channels:
- `mendeley_uoemd_motor_fault_frame_accel_thermocouple_f64` (msxs4vj48g) kept the temperature column;
- `mendeley_uottawa_bearing_varspeed_encoder_pulse_voltage_f64` (v43hmbwxpm) kept the encoder.

Novelty kind: `new_content_same_modality`.

## Source and rights

- Source: Mendeley Data `y2px5tg92h` version 5, DOI 10.17632/y2px5tg92h.5. Sehri, Dumond & Bouchard, *Data in Brief* 49:109327 (2023), PMC10331275.
- Access: `public-api/zip/y2px5tg92h/download/5` answers 302 to a presigned S3 URL that expires after 300 s. The zip is 3,237,699,953 B, ETag `"638560a4d0ada33b829ebef9cb8ff75a-155"`, plain (non-zip64), 182 entries.
- Only a 300,604,420 B byte-range suffix is fetched: the 60 MAT members, stored contiguously at the end, plus the central directory.
- Pins: each member's central-directory entry, CRC-32 and publisher sha256 (from the API file list) are pinned in `scripts/members.tsv`. Inflated MAT total: 302,563,574 B.
- Licence: the API JSON `data_licence` is "CC BY 4.0" (creativecommons.org/licenses/by/4.0) for the whole deposit, and the article is also CC BY 4.0. download.sh re-checks licence, DOI, version and all 60 pins on every run.

## Shape and conversion

- Natural record: one MAT file, i.e. one complete 10-s, 42 kHz recording of one bearing in one health state.
- Each file holds exactly one variable, named like the file stem: a real double 420000 × 5 miDOUBLE matrix.
- The sample is bytes [3,360,000, 6,720,000) of the column-major real part (MATLAB `<stem>(:,2)`, microphone, V), copied unchanged as little-endian float64.
- The accelerometer (column 1), the speed/load row-0 markers (columns 3/4) and the temperature (column 5) are not emitted. The markers are validated and recorded in the index.
- Two healthy recordings are excluded and pinned by name, because their microphone sits on a large DC offset:
  - H_2_0: mean +1.707 V; partly off the lattice; its accelerometer is also offset by +164.
  - H_19_0: mean +0.415 V.
- Every emitted file has |mean| < 0.053 V.

## Accepted output

- Source MAT files validated: 60
- Excluded: 2 (H_2_0, H_19_0; DC-biased microphone)
- Primary samples: 58: 18 healthy, plus inner-race, outer-race, ball and cage faults × 5 bearings × developing/faulty
- Values per sample: 420,000 (min = median = max)
- Primary values: 24,360,000
- Primary bytes: 194,880,000
- Value range: −0.658463 to +0.671750 V
- ADC lattice: step 3.287723e-4 V, offset 6.79e-5 V, codes −2003..2043, max residual 0.002 code, refit over 2,769 pooled distinct values
- Distinct values per file: 132 to 2,479
- Max mode fraction: 0.0214
- Speed markers: 1700–2190 rpm
- Load markers: 400 N (48 files), 0 N (10 ball-fault files)
- Strict v2: OK. best_bf 10.04, gap −1.17%. Nearest family `dandi_002010_vanderhorst_mouse_gait_emg_voltage_f64:gcn_l`, fdist 0.289, d_bf 0.31, not a clone. No redundant, sibling-clone, fill or interleave flags.

## Judge checks

- `gate.py staging/<id>`: PASS, no warnings.
- `verify.sh`: run by me, passed. The independent MAT walker byte-compares all 58 samples; it also re-checks the markers, the exclusions, the grid, the lattice refit and the manifest totals.
- Byte inspection: done with my own `struct` decode of all 58 samples.
  - 0 float32-exact values; the 6-dp grid holds except the exporter's code-0 value 6.78e-05.
  - Zero-centred signals.
  - Lag-1 autocorrelation 0.53–0.999 and zero-crossing rate 356–13,462 /s: healthy recordings are low-frequency dominated, faulty ones impulsive.
- Raw MAT decode: done independently on H_15_0, C_17_1 and H_2_0. Column 1 is the accelerometer (step 0.032232), column 2 the microphone (step 0.000328), columns 3/4 single row-0 markers.
- Near-duplicates: none. No 48-value window is shared between any two files (sampled hashes), and same-bearing developing/faulty pairs are uncorrelated (|r| < 0.09).
- Rights: read the licence fields in the downloaded API JSON myself. Grepped the recipe for credentials: none.
- Novelty:
  - `novelty.py --url` crashes inside the tool ("Invalid IPv6 URL" raised by a corpus manifest URL).
  - Hand search: y2px5tg92h appears in no `datasets/` manifest, no registry row, and nowhere in the downstream 64-bit corpus (491 numeric dataset directories, 177 le-u64 transformer families, none bearing or audio).
  - `--terms` matched only this candidate.
  - `--type pcm_audio` shows KAIST as the only 64-bit audio family.
