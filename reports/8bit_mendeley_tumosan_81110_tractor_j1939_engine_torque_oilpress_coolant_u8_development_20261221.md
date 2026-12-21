# Tümosan 81.110 tractor J1939 engine torque and oil pressure uint8 development

## Outcome

Accepted `mendeley_tumosan_81110_tractor_j1939_engine_torque_oilpress_coolant_u8`. The recipe collects real-world SAE J1939 engine-bus parameters from one Tümosan 81.110 Powershuttle tractor (105 hp, 450 Nm reference torque). They were logged at 10 Hz during in-field soil tillage in the Konya Plain, Turkey. Two native 1-byte SPNs are emitted as their raw J1939 codes, one sample per published field session:

- `engine_actual_percent_torque_spn513_u8`: SPN 513, EEC1 (PGN 61444), code = percent + 125
- `engine_oil_pressure_spn100_u8`: SPN 100, EFL/P1 (PGN 65263), code = kPa / 4

These are the first tractor (off-road diesel) J1939 engine-bus traces in the corpus. Within the existing `vehicle_telemetry` modality they count as a new source: comma2k19 RAV4 gas pedal u8, AEGIS OBD PIDs u8, OpenF1, Digitraffic train speed and others already cover that modality. Strict v2 measured the recipe OK, with no redundant series, sibling clones, fill warnings or interleave warnings.

The candidate id still contains `coolant`, but SPN 110 coolant temperature is intentionally not emitted. The README documents this, and the manifest name and series list are accurate.

## Source and rights

- Source: Mendeley Data `bbjtjrsxvx` version 3 (Dana, Ozener, Tellioglu; Tümosan Teknoloji Mühendislik / Yildiz Technical University). Published 2026-09-06, DOI 10.17632/bbjtjrsxvx.3. Data article: Data in Brief 2026, PMC13587045.
- Bulk zip: `https://data.mendeley.com/public-api/zip/bbjtjrsxvx/download/3`. It answers 302 to a presigned S3 object `bbjtjrsxvx-3.zip` of 19,796,038 bytes with 17 members; the local sha256 is `63e2371a51de357029b10c6948cc5cb962b6cde420aa9fac2f77bf8190151b92`.
- Pins in `scripts/tumosan_pins.py`:
  - total size;
  - central directory offset 19,793,789 and size 2,227;
  - sha256 of the CD+EOCD tail;
  - CRC32, compressed and uncompressed size and offset of the 10 `FIELD_n_TUMOSAN_81110P_TILLAGE_OP_RAW.tab` members, `README.txt` and `tumosan_1_8_8_3.dbc`.
- The per-file endpoint is behind a Cloudflare 403 challenge, so only the bulk zip is used. `FIELD_FILES.rar` (a RAR5 copy) is downloaded with the zip but never read.
- Licence: CC BY 4.0. The Mendeley public API record v3 gives `data_licence.short_name = "CC BY 4.0"`, url `http://creativecommons.org/licenses/by/4.0`, and `README.txt` ends "This dataset is licensed under a Creative Commons Attribution 4.0 International (CC BY 4.0) license." download.sh refetches the record every run and requires the id, version, DOI, name and licence.
- Safety: machine telemetry only. Upstream withholds absolute dates and absolute GNSS. The recipe emits no time, position or operator information.

## Shape and conversion

- Natural record: one `FIELD_n` session file, i.e. one continuous soil-tillage session on one worked field on an exact 100 ms grid. The two series give one sample each per session (`FIELD_NN.bin`).
- The upstream tables hold values that the authors' server decoded with the shipped DBC (`75.00`, `416.00`). The DBC definitions are required verbatim:
  - `SG_ ActualEngine_PercTorque : 16|8@1+ (1,-125) [-125|125] "%"` in EEC1
  - `SG_ EngOilPress : 24|8@1+ (4,0) [0|1000] "kPa"` in EFL_P1

  Both are 1-byte bus fields, and the recipe inverts the scaling exactly:
  - torque: code = v + 125, where v must be an exact integer in -125..125;
  - oil pressure: code = kPa / 4, where kPa must be an exact multiple of 4 in 0..1000.
- Fatal in both build and verify:
  - a blank or non-numeric value, or a value off the lattice;
  - a ragged row;
  - a break in time_ms = 100·row;
  - a row count different from the upstream README;
  - a KeypadButton different from the pinned implement code.
- Degeneracy rules, fatal in both build and verify:
  - torque needs at least 30 distinct codes per session, oil pressure at least 10;
  - the modal code may cover at most 50 % of a session;
  - no two samples may be identical.
- Not collected:
  - EngCoolantTemp (SPN 110): 5-8 distinct codes per session, modal share up to 61 %;
  - 16-bit SPNs (engine speed, fuel rate, oil temperature, wheel speed);
  - OEM hitch and draft channels from a different controller;
  - status flags, fuel level and normalized GNSS.
- Homogeneity: each series is one SPN from one engine ECU (SA 0), one logger, one unit and one lattice. 8 sessions are ploughing (5-furrow reversible plough) and 2 are rotary tilling (PTO tiller, fields 7 and 10). They differ only in load profile, and the implement is recorded per sample in the index.

## Accepted output

| field | implement | rows | torque codes (distinct, modal share) | oil codes (distinct, modal share) |
|---|---|---|---|---|
| 1 | plough | 48,247 | 125-226 (102, 0.101) | 10-105 (53) |
| 2 | plough | 140,948 | 125-239 (112) | 0-106 (31) |
| 3 | plough | 54,429 | 125-228 (104) | 10-116 (86) |
| 4 | plough | 70,588 | 125-239 (108) | 77-109 (33) |
| 5 | plough | 132,103 | 125-239 (115) | 0-104 (57) |
| 6 | plough | 56,056 | 125-226 (102) | 10-95 (56) |
| 7 | rotary tiller | 64,448 | 125-239 (101) | 0-110 (83) |
| 8 | plough | 181,488 | 125-239 (113, 0.067) | 0-108 (36, 0.295) |
| 9 | plough | 51,754 | 125-225 (101, 0.081) | 10-98 (65, 0.119) |
| 10 | rotary tiller | 89,194 | 125-239 (103, 0.050) | 0-102 (25, 0.267) |

- Primary samples: 20 (10 per series)
- Primary values: 1,778,510 (889,255 per series)
- Primary bytes: 1,778,510 (uint8)
- Minimum sample: 48,247 values
- Median sample: 67,518 values
- Maximum sample: 181,488 values
- Aggregate decoded SHA-256 (series order, then field order): `505afc28dea2185634489ddfac55786b48fea192bafd25f5582b781ab369c3b5`
- Strict v2:
  - torque: best_bf 2.60, top op `zl.delta_int`, gap 1.55 %, nearest fdist 0.305 (chestxray14 u8, not a clone)
  - oil pressure: best_bf 49.9, top op `zl.sparse_num`, gap 4.01 %, nearest fdist 0.252 (solar8000 etco2 u8, d_bf 1.66, not a clone)
  - verdict OK

## Judge checks

- `python3 tools/autocollect/gate.py staging/<id>`: PASS, with no warnings.
- `bash staging/<id>/verify.sh` re-run by the judge: selftest ok, all 20 samples byte-identical to the independent re-derivation (stdlib zipfile + string arithmetic), index stats and manifest totals matched. build.sh, verify.sh and the scripts contain no network calls.
- Source inspection (stdlib zipfile):
  - README.txt confirms decoded J1939 values, the 10 Hz uniform grid, row counts summing to 889,255, the SPN/PGN assignments and the CC BY 4.0 licence.
  - The DBC lines and their messages (EEC1 2364539904, EFL_P1 2566844414) are confirmed.
- Bytes:
  - Torque deltas are dominated by 0/±1-3, as expected for a live 10 Hz ECU signal. The distribution peaks at 68-77 % load, with a secondary mass at idle.
  - Torque runs of 300-1,586 rows are genuine idle: engine speed keeps varying while vehicle speed is constant. They are not link-dropout fill.
  - Rows identical in every column are 0.4-5.4 % per file, with maximum runs of 6-119.
  - Oil pressure is a slow, sample-and-held plateau signal on the upstream 10 Hz grid, with 92-98 % zero deltas and modal share ≤36 %. Its 24 zero-code rows are engine shutdowns.
  - There are no negative-torque rows. Code 239 (114 %) lies within the J1939 and DBC range.
- Coolant drop verified: 5-8 distinct values per session, modal share 0.26-0.61.
- Rights: the judge fetched the Mendeley public API v3 record live and confirmed CC BY 4.0, id, version and DOI. No credentials in any script.
- Novelty:
  - `novelty.py --url data.mendeley.com/public-api/zip/bbjtjrsxvx`: no match anywhere. The full-https form crashed inside novelty.py on another recipe's URL.
  - `--terms tumosan bbjtjrsxvx J1939 PercTorque ...`: only this staging recipe and the screened-out TUM Fendt ledger row (a different tractor and host).
  - Same archive or instrument line: 0 hits.
  - `--type vehicle_telemetry` (7 members): none is off-road diesel J1939 torque or oil pressure.
- Volume: the entire published population is used. 1.78 MB from a 19.8 MB zip is comparable to accepted u8 vehicle-telemetry recipes: comma2k19 RAV4 gas pedal 395,018 B, AEGIS OBD 679,651 B.
