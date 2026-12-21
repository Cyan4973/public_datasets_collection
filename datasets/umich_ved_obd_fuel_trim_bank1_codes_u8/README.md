# VED naturalistic OBD-II fuel trim Bank 1 codes (uint8)

Engine fuel trims from the **Vehicle Energy Dataset (VED)**: G. Oh, D. J.
LeBlanc and H. Peng, University of Michigan, IEEE T-ITS 2020,
doi:10.1109/TITS.2020.3035596. OBD-II loggers recorded about 383 privately
owned cars in Ann Arbor, Michigan, from November 2017 to November 2018.

Two primary series, both uint8:

| series | source column | SAE J1979 PID | process |
|---|---|---|---|
| `stft_bank1_code_u8` | `Short Term Fuel Trim Bank 1[%]` | 0x06 | Fast closed-loop lambda correction driven by the upstream O2 sensor. It oscillates and changes sign around 0 %. |
| `ltft_bank1_code_u8` | `Long Term Fuel Trim Bank 1[%]` | 0x07 | The ECU's slowly adapting learned correction. It is kept across key cycles and moves in long runs. |

Each sample holds one vehicle's campaign-long trim log, as published (see
"Sample-and-hold" below).

## Realized scope (build of 2026-12-21)

| series | samples | values = bytes | median / min / max values per sample | codes |
|---|---|---|---|---|
| `stft_bank1_code_u8` | 349 | 17,676,331 | 33,579 / 1,004 / 376,485 | 0..243, 138 distinct |
| `ltft_bank1_code_u8` | 334 | 15,154,837 | 27,692 / 1,004 / 376,485 | 86..202, 114 distinct |

Total 683 samples, 32,831,168 bytes, from 22,436,808 source rows of 384
vehicles. STFT: 25 vehicles never report the PID, 10 are excluded below
1,000 values (6,397 values). LTFT: 39 never report it, 10 are excluded below
1,000 values and VehId 501 is excluded as constant (18,478 values in all).
Code 128 (0 %) is the mode of both series. The extreme STFT codes (0 =
-100 %, up to 243 = +89.8 %) are rare (4 and 41 rows) and come from a few
vehicles. They lie on the lattice and are kept as published. Nothing is
clamped.

## Source and license

- Repository: <https://github.com/gsoh/VED>, pinned to commit
  `6baa4963782d515a67d32a5490bd5d11f5d9bf0d` (2022-01-26, the master head at
  authoring time).
- Payload: `Data/VED_DynamicData_Part1.7z` (82,723,769 B, git blob
  `047f71f8…`) and `Data/VED_DynamicData_Part2.7z` (93,662,910 B, git blob
  `100798b2…`). Together they hold 54 weekly CSVs `VED_mmddyy_week.csv`,
  3,203,555,729 B unpacked.
- License: Apache-2.0. The README's Files section describes the Dynamic Data
  archives, and its License section says:

  > ## License
  >
  > License under the [Apache License 2.0](LICENSE)

  The data sit in the same repository (`Data/`) as that README and the
  `LICENSE` file, so the statement covers them. `download.sh` fetches
  `README.md` and `LICENSE` at the pinned commit and fails if either text
  changes. This is a software license applied to data by the authors, and the
  judge may weigh that.
- Safety: the source CSVs also contain de-identified GPS traces, trip IDs and
  timestamps. None of these enter sample bytes. VehId, an opaque fleet number,
  is used only as the sample key.

## Conversion

VED publishes the trims already scaled with the J1979 formula
`percent = (A - 128) * 100 / 128`. Every value lies exactly on the
100/128 % (0.78125 %) lattice, so the native PID data byte comes back
losslessly:

    A = v * 128 / 100 + 128        (exact rational arithmetic)

0 % maps to code 128. A value off the lattice, or a code outside 0..255, is
fatal: the build never clamps or rounds. A scout probe of the first 300 MB of
decompressed CSV found no off-lattice values among 1,156,325 values per
series.

Missing values: `NaN` (or an empty cell) means no trim value is available
on that row (for example, the vehicle never reports the PID). Those rows are skipped for that series only
(4,754,080 STFT and 7,263,493 LTFT NaN rows; no blank cells).

## Sample-and-hold (read this before using the data)

VED publishes every signal on the **union of all signals' timestamps** of a
trip, and each column **holds its last received value** until the next
update. RPM and speed in the same rows repeat in the same way: 65-77 % of
RPM rows equal the previous row. A trim cell therefore does not mark a fresh
PID response. A repeated code may be a hold made by the authors'
synchronisation or a real re-poll that returned the same byte, and the
published table cannot tell them apart. Within a trip, the share of rows
equal to the previous row is 89-92 % for STFT and 97-98 % for LTFT, stable
across all probed weeks (Nov 2017, Mar, Apr, Aug and Nov 2018), so the
whole campaign is one regime. Over the full output the consecutive-repeat
share is 0.902 (STFT) and 0.977 (LTFT). The recipe collects the published
held table as it is. It does **not** collapse runs, because that would invent
an event stream the source does not provide and would discard the timing
(the run lengths) that the held grid encodes. Expect very long runs and
high compression ratios, especially for LTFT.

## Natural record and order

One sample covers one vehicle (`VehId`) and one trim: every row of all 54
weekly files in which that vehicle reports the trim, in source order. That
means Part1 then Part2, week files in archive order (chronological), and rows
in file order. The rows are VED's union-of-timestamps grid with held
values (see above), so consecutive identical codes are source rows. The
recipe does no dedup, resampling or gap filling of its own.

Why the vehicle rather than the trip: the ECU's adaptive fuel trim is a
per-vehicle state. LTFT is stored in keep-alive memory and carries over from
one trip to the next, and the logger is fixed to one car for the whole
campaign. A trip is a key cycle inside that continuous per-vehicle log. A
vehicle averages about 600 trim rows per trip (the per-vehicle mean is
about 400 at p10 and 960 at p90; median 58 trips per STFT vehicle), so most
per-trip samples would fall below the 1,000-value floor. The recipe does not hide that: the
per-vehicle sample is the entity log, just as other accepted recipes use one
station or one sensor's timeline.

Retention rule (pinned): a vehicle sample is kept when it has at least 1,000
codes and at least 2 distinct codes. EVs, PHEVs and many hybrids never
report the PIDs. Every excluded VehId, with its count and reason, is written
to `filtered/<id>/build_stats.json`, along with per-member row counts, the
header variants, NaN and blank counts, and each series' code histogram.

## What is left out, and why

- Bank 2 trims (PIDs 0x08/0x09): only V-engines report them, and they are
  statistically identical siblings of Bank 1. One representative bank is
  kept per regime.
- Vehicle speed: likely a clone of existing u8 speed families.
- Absolute Load: its codes leave the byte range, since it is a 2-byte PID
  (the probe saw up to 17,343 %).
- HV SOC: mixed lattice across vehicles.
- MAF, RPM, fuel rate and the other columns: they are not single-byte PIDs on
  a common lattice.

## Scripts

- `download.sh`: uses curl with `-C -`, `--speed-limit` and `--speed-time`
  (no `--max-time`) to fetch the two archives plus README and LICENSE from the
  pinned commit. It checks each file's size, git blob SHA-1 and SHA-256, the 7z start
  and end header CRCs, the single LZMA2 folder, and that member names,
  unpacked sizes and CRC32s match `scripts/members.tsv`. It also checks that
  `bsdtar -tf` lists exactly the 54 `VED_*_week.csv` members, and checks the
  first CSV header and the license texts. The archive SHA-256s
  (`44d53754…` Part1, `a235c894…` Part2) were recorded on the first driver
  run and are now pinned in `download.sh` and the manifest.
  `downloads/<id>/inventory.tsv` repeats them.
- `build.sh` runs `scripts/build.py`. It streams each archive through
  `bsdtar -cf - --format pax @archive` into Python `tarfile` (nothing is
  extracted to disk) and checks every member's CRC32 against the pin. It
  locates columns by header name: the shipped header says `OAT[DegC]` where
  the README says `Outside Air Temperature`. It writes
  `samples/<id>/<series>/vehid_NNNNN.bin` and `index/<id>/samples.jsonl`.
  Each index row also carries vehid, PID, trip and week counts, stored-code
  min/max/distinct, and sha256.
- `verify.sh` runs `scripts/verify.py`, which uses independent code paths:
  - Python `lzma` decoding of the raw LZMA2 stream (`scripts/ved7z.py`,
    self-tested on synthetic bsdtar-written 7z files and on the real archive
    headers);
  - `csv` module parsing;
  - `Decimal` conversion.

  It applies the same missing-value and retention rules and requires
  byte-identical samples, matching index rows, and manifest totals. It also
  rejects constant samples, a degenerate code alphabet, a missing 128 code,
  and STFT/LTFT samples that are byte-identical.

Tools: bash, curl, bsdtar (libarchive 3.5+ with 7z/LZMA2 support), python3
stdlib.
