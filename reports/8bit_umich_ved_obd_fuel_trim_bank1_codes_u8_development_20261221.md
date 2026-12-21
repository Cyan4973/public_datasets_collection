# VED OBD-II fuel trim Bank 1 codes uint8 development

## Outcome

Accepted `umich_ved_obd_fuel_trim_bank1_codes_u8` from the University of
Michigan Vehicle Energy Dataset (VED; Oh, LeBlanc, Peng, IEEE T-ITS 2020).
There are two primary uint8 series:

- **Short-term fuel trim, Bank 1** (SAE J1979 PID 0x06): the fast closed-loop correction.
- **Long-term fuel trim, Bank 1** (PID 0x07): the slowly adapting learned correction.

Both are stored as the native J1979 single-byte code A, where
percent = (A − 128) × 100 / 128. Each series has one sample per vehicle,
covering that vehicle's whole logging campaign.

This is the first fuel-trim family in the corpus. The nearest family,
`zenodo_aegis_obd_pid_u8`, keeps only OBD PIDs whose published values are
exact integers, so it has no fuel trims.

## Source and rights

- Repository: `github.com/gsoh/VED`, pinned commit
  `6baa4963782d515a67d32a5490bd5d11f5d9bf0d`, which is the current master head.
- Payload:
  - `Data/VED_DynamicData_Part1.7z`: 82,723,769 B, SHA-256 `44d53754…8c61`.
  - `Data/VED_DynamicData_Part2.7z`: 93,662,910 B, SHA-256 `a235c894…c701`.
  - Together they hold 54 weekly CSVs, 3,203,555,729 B unpacked.
- License: Apache-2.0.
  - The README describes the Dynamic Data archives and ends with "## License — License under the [Apache License 2.0](LICENSE)".
  - The data live in the same repository as that statement.
  - GitHub labels the repository Apache-2.0 (spdxId `Apache-2.0`).
  - `download.sh` fails if the README license line or the LICENSE text changes.
- Safety: the source CSVs carry de-identified GPS traces, timestamps and trip IDs. None of these enter sample bytes. VehId is used only as the sample key.

## Shape and conversion

**Decoding**
- `build.sh` streams the archives through `bsdtar` into `tarfile`; nothing is extracted to disk.
- It checks each member's CRC32 against the pin and locates columns by header name.

**Conversion**
- Code A = v × 128 / 100 + 128, computed in exact rational arithmetic.
- A value off the lattice, or a code outside 0..255, is fatal. None occurred across 32.8M values.
- `NaN` cells are skipped for that series only.
- Rows keep source order: week file, then row. Nothing is deduplicated or resampled.

**Natural record**
- One sample is one vehicle's log across all weeks.
- LTFT is ECU keep-alive state that carries over between trips.
- This follows the entity-history precedent, where one station's history merged across annual archives counts as the natural record.

**Sample-and-hold**
- VED publishes every signal on the union of all signals' timestamps and holds each column's last value between updates.
- Consecutive repeats are therefore 0.902 of STFT rows and 0.977 of LTFT rows.
- The recipe keeps this table as published and documents it.

**Left out**
- Bank 2 trims (sibling series).
- Speed (a likely clone of existing speed families).
- Absolute Load (codes exceed 255).
- HV SOC (mixed lattice across vehicles).

## Accepted output

- Source rows: 22,436,808 from 54 weekly members, covering 384 VehIds.
- `stft_bank1_code_u8`:
  - 349 samples, 17,676,331 values (bytes).
  - Sample size: median 33,579, min 1,004, max 376,485 values.
  - Codes 0..243, 138 distinct.
  - Excluded: 25 vehicles never report the PID; 10 fall below 1,000 values (6,397 values).
  - Aggregate SHA-256 `dce41e80f2a3df1c10708f3d0a409f575b8fee108dd574890d841f3673e3a2a1`.
- `ltft_bank1_code_u8`:
  - 334 samples, 15,154,837 values (bytes).
  - Sample size: median 27,692, min 1,004, max 376,485 values.
  - Codes 86..202, 114 distinct.
  - Excluded: 39 vehicles never report the PID; 10 fall below 1,000 values; VehId 501 is constant (18,478 values excluded in all).
  - Aggregate SHA-256 `b95954866577ef140fdc6261e2c2e028e3d3062c5213ef3fb7a9764bb2484e05`.
- Total: 683 samples, 32,831,168 bytes. Gate median 30,636 values.
- Strict v2 (driver):
  - Both series OK.
  - STFT: best_bf 8.00, gap −0.59 %, nearest `tr_train:mitbih_v1_u8` at fdist 0.3098.
  - LTFT: best_bf 30.65, gap −6.52 %, same nearest family at fdist 0.3481.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **Verify:** I ran `verify.sh` (rc 0, 54 s). It uses an independent pure-Python LZMA2/7z decoder, the csv module and Decimal, and matches the stored samples, index and manifest totals byte for byte.
- **Rights:**
  - I read the downloaded README and LICENSE at the pinned commit.
  - The live GitHub page shows the Apache-2.0 label and confirms 6baa496 is the head.
  - No credentials or network code appear in the build or verify scripts.
- **Bytes**, using stdlib scans of all 683 samples plus 12 inspected in detail:
  - STFT has 93.7 % of codes within ±10 of 128; LTFT has 91.6 %.
  - Per-sample repeat share forms one band per series (STFT p10–p90 0.87–0.93, LTFT 0.97–0.99).
  - No duplicate samples, and no STFT/LTFT pair is byte-identical.
  - The outliers are physically plausible: persistent lean-correction vehicles, and hybrids whose STFT sits at 128.
- **Hold check:** in raw `VED_171101_week.csv` rows (vehicle 494, trip 1016), STFT changes about every 5 s while rows arrive every 0.1–1 s and RPM/MAF are held the same way. The repeats come from the upstream grid, not from the recipe. Accepted precedent keeps published sample-and-hold too (GOES-16 SGPS, the drilling blackbox, PVDAQ).
- **Novelty:**
  - `novelty.py --terms` shows no matches outside this candidate.
  - `--type/--instrument/--archive` show 0 matches each.
  - `--url` crashes on an existing recipe URL ("Invalid IPv6 URL", a tool bug), so I grepped `datasets/`, `staging/`, `attempts/` and `reports/` by hand: no other hits.
