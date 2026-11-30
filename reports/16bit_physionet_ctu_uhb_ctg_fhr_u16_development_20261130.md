# PhysioNet CTU-UHB intrapartum CTG fetal heart rate uint16 development

## Outcome

Accepted `physionet_ctu_uhb_ctg_fhr_u16` from the immutable PhysioNet CTU-UHB
Intrapartum Cardiotocography Database v1.0.0 (DOI 10.13026/C22013).

This is the first cardiotocography (fetal-monitoring) family. The nearest
local material is `zenodo_mturk_fitbit_heartrate_u8`: adult wrist heart rate in
integer bpm at an irregular 1–15 s cadence, at 8 bits. This recipe holds the
monitor-derived fetal heart rate at 4 Hz on a bpm×100 code scale, with the
monitor's native zero dropouts. The 16-bit PhysioNet neighbours (EHG, ICP,
PPG, PCG, sEMG) are biopotential or pressure ADC waveforms, not rate traces.

The recipe passed on the second repair cycle. The first judge found that the
documentation claimed a 0.25 bpm lattice in every record, which the data do
not support. The repair added a per-sample `nonzero_code_gcd` field and
replaced the false claim with the realized resolution facts.

## Source and rights

- Source: PhysioNet open S3 mirror
  `physionet-open.s3.amazonaws.com/ctu-uhb-ctgdb/1.0.0/`. Its `SHA256SUMS.txt`
  is byte-identical to the physionet.org one.
- Pinned `SHA256SUMS.txt` (81,919 B, 1,107 entries):
  `48f264e5ac64b2727014635bf71efe7dd6d52c948e2b8caa5f93067bafddcd0c`. It
  pins RECORDS and every `.hea`/`.dat` file.
- Source bytes: 552 `.dat` files (39,300,708 B) and 552 `.hea` files
  (511,596 B).
- License: Open Data Commons Attribution License v1.0 (ODC-By-1.0). The
  project page states under Access Policy: "Anyone can access the files, as
  long as they conform to the terms of the specified license. License Open
  Data Commons Attribution License v1.0". The release ships no LICENSE file,
  so `download.sh` saves the page and fails unless it still names the license
  and the DOI.
- Citation: Chudáček et al. 2014, BMC Pregnancy and Childbirth 14:16, plus
  the dataset DOI and the standard PhysioNet citation.
- Safety: de-identified records named by a 4-digit id. Only the FHR codes
  are emitted. `#Rec. type` (acquisition method) is kept in the index; every
  clinical or outcome comment is ignored.

## Shape and conversion

- Each natural record is one labour recording.
- Every header must declare `NNNN 2 4 <frames>`, with signal 0
  `NNNN.dat 16 100(0)/bpm 12 0 … FHR` and signal 1 `… 100/nd … UC`. Any
  deviation fails the download.
- Each `.dat` holds `[FHR, UC]` frames of signed little-endian int16.
- The build takes signal 0, checks the header's initial value and the 16-bit
  WFDB checksum of both signals, and asserts every FHR code is ≥ 0 and a
  multiple of 25.
- It writes the words unchanged as little-endian uint16. The output is
  byte-identical to the stored source words.
- Code = bpm × 100, and 0 is the monitor's signal-loss value. Nothing is
  rescaled, interpolated or dropped.
- Code resolution is disclosed and pinned, not filtered:
  - 498 records use the full 25-code (0.25 bpm) lattice throughout.
  - 46 records have every non-zero code on the nested 100-code (1 bpm)
    sub-lattice: 14 Rec. type 1, 31 Rec. type 2, 1 Rec. type 12.
  - 8 records (1064, 1091, 1098, 1352, 1405, 1482, 2012, 2014) switch from
    25-code to 100-code resolution partway through.
- Unit, scale, rate and value range are shared, and resolution changes
  inside recordings. The series is therefore kept whole, with
  `nonzero_code_gcd` and `rec_type` stored per index row.
- Excluded: the UC (tocodynamometer) channel, all clinical header comments,
  `ANNOTATIONS` (empty) and `wfdbcal`.

## Accepted output

- Records validated: 552 (1001–1506 and 2001–2046)
- Primary series: `ctu_uhb_ctg_fhr_u16` (uint16 LE)
- Primary samples: 552
- Primary values: 9,825,177
- Primary bytes: 19,650,354
- Values per sample: minimum 14,400, median 17,210, maximum 21,620
- Rec. type tally: {1: 413, 2: 102, 12: 35, -1: 2}
- `nonzero_code_gcd` tally: {25: 506, 100: 46}
- Non-zero code range: 3,000–29,300 (30–293 bpm), with 99.86% in
  5,000–20,000
- Signal loss (code 0):
  - 19.08% of all values
  - per record 0–53.5% (median 18.3%)
  - 0 is the mode in 484 records; 5 records exceed 50% zeros
    (1058, 1431, 2006, 2013, 2025)
- Smallest sample: 48 distinct values, and at least 18.2% of steps change
  value
- Aggregate decoded SHA-256 (samples concatenated in RECORDS order):
  `1dbd88deda607efd39ad4e478540736d341d92ec8ec9a38447456798a7a3be7b`
- zlsim breadth: OK. Nearest family is `downstream:tum_rgbd_depth_u16` at
  distance 0.0935 (compression loss 0.082); own ratio 6.45.

## Judge checks

- **Gate:** `gate.py` passed with no warnings.
- **Verify:** I ran `verify.sh` myself and it passed (`verify ok`, 3.4 s).
  `build.sh` reads only local files under `.data/downloads`.
- **Independent decode:** a struct `<h` decode of the source `.dat` for 11
  records (1001, 1064, 1105, 1405, 1506, 2001, 2012, 2025, 1058, 1200, 1350)
  equals the samples' `<H` values exactly.
  - Traces are plausible stepwise FHR, mostly 110–160 bpm, with held value
    pairs.
  - Typical deltas are 0/25/50/75/100 codes.
- **Resolution, re-derived on all 552 samples:**
  - The gcd tally is {25: 506, 100: 46}.
  - Exactly 8 records have a coarse tail of 0.42–0.97 of their non-zero
    codes; every other record has at most 0.002.
  - These are the only records whose fine-code fraction is between 0 and 0.5.
  - The builder's addition of 1405 (fine-code fraction 0.027) to the previous
    judge's list of 7 is correct.
- **Documentation:** the README per-type medians match the bytes:
  - signal loss 0.205 / 0.113 / 0.077, distinct values 351 / 273 / 199
    (types 1 / 12 / 2);
  - full-lattice medians 357 (type 1) and 228 (type 2);
  - gcd-100 medians 106.5 (type 1) and 100 (type 2).
  - All 46 records in the 2xxx range have `#Deliv. type 2` (caesarean), as
    the README states.
- **Duplicates:** no 1-minute window (240 values, mostly non-zero) is shared
  between records, and all sample hashes are unique.
- **Rights:** the license wording is present in the saved page and in a live
  probe. No credential patterns in any script. The safety flags match the 8
  accepted PhysioNet recipes.
- **Novelty:** `novelty.py` on both URLs, the terms, and the
  type/instrument/archive keys found no CTG or fetal-heart-rate family
  locally, in the registry, or downstream.
- **Homogeneity:** unlike the per-record, header-separated step-1/step-16
  split in `physionet_tpehg_ehg_i16`:
  - the two lattices here are nested (100 vs 25);
  - the coarse group is a minority (46 of 552);
  - resolution is not set by any header field;
  - it changes inside 8 recordings.

  Keeping the series whole, with per-sample disclosure, follows the previous
  judge's ruling.
- **Cosmetic nits (not blocking):**
  - In the README Output section, the sentence beginning "Across all 552
    records" is wrongly indented under a sub-bullet.
  - The README gives the per-record median signal loss as 18.4%; the realized
    value is 0.1834 (18.3%).
