# Tumosan 81.110 tractor J1939 engine torque and oil pressure codes (u8)

Real-world SAE J1939 engine-bus parameters of one Tumosan 81.110 Powershuttle
tractor (105 hp, 450 Nm reference torque). The data were logged at 10 Hz by a
custom CAN telemetry unit during in-field soil tillage in the Konya Plain,
Turkey. Source: Mendeley Data `bbjtjrsxvx` version 3, CC BY 4.0
(Dana, Ozener, Tellioglu; data article in Data in Brief 2026, PMC13587045).

## What is collected

| series | J1939 | code -> physical | realized codes |
|---|---|---|---|
| `engine_actual_percent_torque_spn513_u8` | SPN 513, PGN 61444 (EEC1) | % = code - 125 | 125-239 |
| `engine_oil_pressure_spn100_u8` | SPN 100, PGN 65263 | kPa = 4 * code | 0-116 |

There is one sample per published field session, `FIELD_NN.bin`, in time
order on the exact 100 ms grid. The 10 sessions give 20 samples, 889,255
values per series and 1,778,510 bytes in total.

| field | implement | rows |
|---|---|---|
| 1, 2, 3, 4, 5, 6, 8, 9 | Unallar 5-furrow reversible plough (draft, no PTO) | 48,247 / 140,948 / 54,429 / 70,588 / 132,103 / 56,056 / 181,488 / 51,754 |
| 7, 10 | Hisarlar Alabora 300 rotary tiller (3 m, PTO-driven) | 64,448 / 89,194 |

The 8 ploughing sessions and the 2 rotary-tilling sessions are mixed in each
series. They share the tractor, the engine ECU, the logger, the SPN and its
lattice. They differ only in load profile. The implement is recorded per
sample in the index (`implement`), and the build checks it against the
upstream KeypadButton channel, which is constant within each file.

## Conversion

The upstream `.tab` files hold values decoded with the shipped
`tumosan_1_8_8_3.dbc`, for example `75.00` and `416.00`. Both signals are
1-byte fields on the bus. The recipe inverts the DBC scaling exactly:

- torque: `code = value + 125`. The value must be an exact integer in -125..125.
- oil pressure: `code = kPa / 4`. The value must be an exact multiple of 4 kPa
  in 0..1000.

Any value off the lattice is fatal. So are a blank, a broken 100 ms grid,
ragged rows and a row count that differs from the upstream README. The build
also requires both DBC signal definitions verbatim in the shipped DBC. Each
output byte therefore equals the transmitted J1939 data byte.

## Not collected

- `EngCoolantTemp` (SPN 110): the candidate id names it, but it is dropped.
  The probe showed 5-7 distinct values per session, 61 % of FIELD_9 at one
  value, and runs of 80-100 samples. That is degenerate, fill-like material
  and adds nothing as a separate stream.
- Engine speed and fuel rate are 16-bit J1939 SPNs. Hitch and draft channels
  are OEM sensors (the two draft links are symmetric siblings). The
  status/flag channels, fuel level, ATS temperature and normalized GNSS
  columns are other quantities, outside this family.
- `FIELD_FILES.rar` (a RAR5 copy of the tables) arrives inside the zip but is
  never read.

## Scripts

- `download.sh` refetches and validates the metadata record (id, v3, DOI,
  CC BY 4.0). It then downloads the whole 19,796,038-byte bulk zip, resumable
  with `curl --continue-at -`. The per-file endpoint is behind a Cloudflare
  403. The zip is accepted only if its size, the sha256 of its central
  directory, the pinned name/CRC/size/offset of the 12 used members and an
  inflate+CRC of each member all match.
- `build.sh` runs `scripts/selftest.py`, then `scripts/tumosan_build.py`
  (central-directory reader and Decimal converter). It writes samples,
  `index/<id>/samples.jsonl` and `filtered/<id>/ingest_stats.json`.
- `verify.sh` runs the self-test, then `scripts/tumosan_verify.py`. That
  script uses stdlib `zipfile` and a string-arithmetic converter, written
  separately from the build. It byte-compares every sample, recomputes the
  index statistics, applies the degeneracy rules and checks the manifest
  totals.

Degeneracy rules, fatal in both build and verify:
- torque needs at least 30 distinct codes per session, oil pressure at
  least 10
- the modal code may cover at most 50 % of a session
- no two samples may be identical

## Caveats

- There are only 10 natural records per series, but they are the entire
  published population (24.7 h).
- The values are decoded signals, not raw CAN frames. The J1939 code is
  recovered exactly from the integer and 4 kPa lattices, which every row
  must satisfy.
- Some SPNs may be broadcast more slowly than the 10 Hz grid and so appear
  sample-and-held. This shows in the oil-pressure run lengths (mean run
  12-67 samples per session, versus 1.3-1.7 for torque).
- Torque reaches code 239 (114 %) for a few hundred rows in total in
  sessions 2, 4, 5, 7, 8 and 10. That is inside the J1939 0..125 % range and
  the DBC range, so it is kept.
- Oil pressure is code 0 in 24 rows in total: the last 1-20 rows of
  sessions 5, 7, 8 and 10 (engine shutdown at the end of the log) and 3 rows
  in the middle of FIELD_2 (rows 106,815 to 118,899, presumably brief engine
  stops). These are real readings, not sentinels, and are kept.
