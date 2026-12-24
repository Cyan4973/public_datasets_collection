# OOI Slope Base HPIES HEF electrode e1a raw ADC counts int32 development

## Outcome

Accepted `ooi_rs01slbs_hpies_hef_e1a_electrode_adc_counts_i32`. It holds native integer ADC counts of electrode channel e1a of the horizontal electric field (HEF) sensor. The sensor belongs to the UW-APL HPIES (Horizontal Electric Field, Pressure and Inverted Echo Sounder) `HPIESA101` on the OOI Cabled Array Slope Base seafloor node RS01SLBS-LJ01A, at about 2,900 m.

The HEF measures the motional-induction voltage of seawater moving through the geomagnetic field, across Ag-AgCl electrode pairs. A motor swaps the electrodes every half-cycle to cancel electrode drift. The stream therefore holds noise and plateaus on a deployment-dependent ADC offset, with a single-record switching transient at the start of each block.

This is the first seafloor or ocean electric-field family in the corpus. The closest local physics is the land magnetotelluric telluric E-field counts (`earthscope_4p_mt_telluric_efield_lqn_counts_i32`), so this recipe is labelled a new quantity rather than a new modality. It shares the OOI raw archive with 11 accepted `ooi_*` recipes but no source file with any of them. The only other recipe at the same node is the VEL3DB101 MAVS-4 recipe, a different instrument with different files.

## Source and rights

- Source: OOI raw-data archive, <https://rawdata.oceanobservatories.org/files/RS01SLBS/LJ01A/HPIESA101/>, anonymous HTTPS, one port-agent file per UTC day.
- Pinned download: 257 day files, 1,514,411,669 bytes. Each file is pinned by size and nginx ETag in `sources.tsv`. OOI publishes no checksums, so `download.sh` self-hashes each accepted file (SHA-256) into `download_plan.tsv`, and build and verify re-check those hashes.
- Selection (`discover.sh`, 2026-12-23):
  - one complete day per 15-day slot from 2015-07-01, tried by distance to the slot middle, at most 4 candidates per slot;
  - a range-window pre-screen, then a full-day screen at download, build and verify;
  - 279 slots had candidates, 257 were filled, 348 candidates were tried.
- Empty slots:
  - 2015-07-31 to 08-14 and 2015-08-30 to 09-28: calibration-dominated commissioning days;
  - 2023-12-01 to 12-15;
  - 2024-10-26 to 2025-08-06: stub files only.
- License: OOI Data Use Policy 1102-00010, PDF sha256 `52dc5db1709f3a264eec678fa8e71a107d3209b83f5ee7999ea1bf11d8b990d2`, 155,027 bytes.
  - §4.1: "all OOI data will be made publicly available, free of charge … The User is granted the right to use OOI data … for any legal and non-prohibited purpose whatsoever … to access, link to and use, create derivative works, publish, distribute, disseminate, transfer, or copy."
  - §3 puts all data produced by OOI infrastructure under this policy.
  - The User Terms 1102-00020 add the NSF/OOI attribution requirement.
  - These are the same terms as the accepted `ooi_*` recipes. It is not an SPDX license.

## Shape and conversion

- Natural record: one complete UTC-day port-agent file. Natural-record kind: `daily_hpies_port_agent_file`.
- Framing:
  - binary port-agent frames: sync `a3 9d 7a`, type, BE uint16 length, BE uint16 XOR checksum, 8-byte NTP time;
  - XOR-valid type-1 payloads are concatenated in file order before line parsing, because HPIES lines split across frames.
- Record:
  - grammar: `#3__DE <index> <e1c> <e1a> <e1b> <e2c> <e2a> <e2b>[\r]*<crc4>` CR LF;
  - a record is kept only if its CRC-16/KERMIT (OOI `crc3kerm`) verifies;
  - field names follow the OOI `mi-instrument` HPIES driver (`HEFDataParticle`): e1a is the third integer;
  - 45,874 records with a literal two-character `\r` before the `*` are kept, because the CRC covers it and verifies.
- Conversion: `int(e1a)` written as little-endian int32 in file order. There is no calibration, offset removal or filtering. Index min/max are computed from the stored int32 values.
- Excluded:
  - the other five DE channels (e1b/e2a/e2b would be sibling clones; e1c/e2c are dead or on a different offset);
  - DC calibration, DM motor, HE header, status, `#5_AUX` IES and `#2_TOD` records;
  - the Axial unit HPIESA301, a different variance regime.
- Width: the values are native ADC integers below 2^23, about 1.8 to 3.7 × 10^5. In LE byte lanes, lane 3 is always 0 and lane 2 takes 4 values. This is the same shape as the accepted OOI 24-bit-in-32 counts, not a widened small code.

## Accepted output

- Series: `hef_e1a_electrode_adc_counts_i32` (primary, `native_numeric`, int32 LE).
- Samples: 257 days (2015: 9, 2016: 25, 2017: 24, 2018: 24, 2019: 25, 2020: 24, 2021: 24, 2022: 25, 2023: 23, 2024: 20, 2025: 10, 2026: 24).
- Values: 18,109,340. Bytes: 72,437,360.
- Per-sample values: min 55,395, median 70,811, max 71,947.
- Value range: 178,125 to 373,309. Per day: 685 to 32,291 distinct values, mode share ≤ 0.51 %, longest identical run ≤ 5.
- Decode quality: CRC failures 0 on every day. Malformed `#3__DE` occurrences: 405 in total, at most 0.047 % of any day.
- Port-agent clock span: 86,120 to 86,401 s. Two July 2015 days have an unset (1970) port-agent clock; the UTC day is pinned by file name and listing time.
- Aggregate SHA-256 of the samples, concatenated in sorted path order: `a9b08c5277c9aa1c30c12362a244edcecb83c3a58bca143ea892672acc9140fc`.
- Strict v2 (driver): OK.
  - best_bf 3.44 (`zl.delta_int`), gap −0.05 %;
  - nearest: `binance_usdm_futures_1m_klines_2024_q1:trade_count`, fdist 0.1585, d_bf 13.8 %;
  - no redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- `gate.py staging/<id>`: PASS, no warnings.
- `verify.sh`, run by me: exit 0. `verify_ok days=257 bytes=72437360 values=18109340 crc_fail=0 malformed=405`. The independent decoder (sync-scan frames, hand tokeniser, table-driven crc3kerm) matches all 257 build samples byte for byte. build.sh and verify.sh read only local files: there is no network code in them or in the Python scripts.
- Bytes, all 257 samples (stdlib `struct`):
  - index min/max equal the stored values on every sample, and there are no duplicate sample hashes;
  - within-day sigma is 130 to 15,070 counts; value entropy 8.5 to 14.7 bits; delta entropy 7.8 to 9.5 bits;
  - switching spikes are single records of about −20k to −28k counts at block starts;
  - 2018-09-06 shows a genuine offset drift (198k to 242k) after redeployment.
- Raw records:
  - inspected the decoded payload of 2019-01-03 and confirmed the DE grammar and the e1a field position;
  - in 6 days across eras (2015, 2016, 2018, 2021, 2024, 2026), every emitted value comes from an `#3__HE05 E a` or `E b` block, and `C` (calibration) and `f` (motor) blocks carry no DE records;
  - DE index steps by 10 throughout.
- Rights: re-fetched the policy PDF. Its sha256 matches the pin, and I extracted the §4.1 text with a stdlib PDF reader and read the grant myself. No credentials in any script and no personal data.
- Novelty:
  - novelty.py `--terms` and `--type/--instrument/--archive` find no HPIES or ocean E-field family locally, in the registry, the ledger or downstream; downstream le-u32 has only `mt_nims_bfield_vertical_lfz_counts_i32`;
  - `novelty.py --url` crashes ("Invalid IPv6 URL", a tool bug), so I checked by grepping manifests for `HPIESA`/`RS01SLBS`; the only hit is the unrelated VEL3DB101 recipe.
- Documentation nit, not blocking: the README says blocks hold "about 265 records (index 9 … 2649)". That holds from 2018 on; 2015–2016 days have about 102-record half-cycles (index 9 … 1019). Per-record cadence and records per day are unchanged.
