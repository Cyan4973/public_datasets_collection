# XRISM Resolve microcalorimeter pulse-record int16 development

## Outcome

Accepted `heasarc_xrism_resolve_pulse_record_adc_i16`. It holds raw digitized pulse waveforms of triggered events in the 6x6 microcalorimeter array of XRISM Resolve, the JAXA-led X-ray mission with NASA participation launched in 2023.

This is the first XRISM, Hitomi or microcalorimeter material in the local or downstream corpus. The modality is already present: triggered detector ADC pulse waveforms exist as the rodare CeBr3 PMT u16, Auger WCD PMT f32 and IMAP IDEX TOF u16 recipes. This recipe is therefore a new source and a new instrument class (a cryogenic thermal pulse), not a new modality.

## Source and rights

- Source: HEASARC anonymous archive `https://heasarc.gsfc.nasa.gov/FTP/xrism/data/obs/<d>/<obsid>/resolve/event_uf/xa<obsid>rsl_a0pxpr_uf.evt.gz`. HEASARC is the NASA distributor of the ISAS/JAXA DARTS dataset `darts:xrism-data`.
- Pinned: 60 files in `sources.tsv`, each with its Content-Length and Last-Modified (2024-10..2026-12). Together they total 19,761,849,970 bytes; only bytes 0-2,999,999 of each are fetched (180,000,000 bytes).
- License: the ISAS/JAXA Data Policy. The DARTS page lists Copyright Holder ISAS/JAXA and links this policy as the license. The policy allows commercial and non-commercial use, copying and modification. It asks for origin attribution ("ISAS/JAXA") and a description of any modification. It states it follows the Government of Japan Standard Terms of Use 2.0 and is compatible with CC BY 4.0.
- The manifest citation names the origin and describes the modification: column extraction and a byte-order change. HEASARC's policy adds "HEASARC materials are all available freely for your use."
- GPG-encrypted proprietary files are never fetched.

## Shape and conversion

- **Natural record.** Each sample is one EVENTS row's `PULSEREC` field: `TFORM44 = '1040I'`, comment "8 pre-samples + noise data + 8 post-samples". FLG_COMPRESS is set on every kept row, so PULSEREC is the Huffman-expanded telemetry record (EXP_WORD_LEN 1040). The compressed `COMPDATA` bytes are not emitted.
- **Values.** The column has no TZERO, TSCAL or TNULL. Values are copied unchanged from big-endian to little-endian int16, with no baseline subtraction or trimming.
- **Row filter.** A row is kept if PULSEREC_MODE == 0 (ADC samples), RECORD_LEN == 1024, EXP_WORD_LEN == 1040, ERR_CNT == 0 (TZERO 32768 applied), ITYPE is in Hp/Mp/Ms/Lp/Ls, and the waveform is not constant. The first 800 kept rows in file (time) order are taken from each prefix. Each prefix holds 1,560-1,783 complete rows, and no row in any scanned range was rejected.
- **Decoding.** Everything is pure stdlib. Each truncated gzip prefix is inflated, then the walker reads the FITS headers and derives column offsets from all 66 TFORMs. The offsets must sum to NAXIS1 = 3898. A synthetic BINTABLE self-test runs before each build.
- **Waveform.** The baseline sits near -4060 ADU. The pulse peaks near sample 170, dips into an undershoot lobe near sample 275, and returns to baseline by sample 1040. Bright events clip at -8192/8191.

## Accepted output

| Item | Value |
|---|---|
| Observations | 60 (obs/0: 12, obs/1: 13, obs/2: 22, obs/3: 9, obs/9: 4), DATE-OBS 2023-10-19..2026-08-31 |
| Primary samples | 48,000 (800 per observation) |
| Values per sample | 1,040 (minimum = median = maximum) |
| Primary values | 49,920,000 |
| Primary bytes | 99,840,000 |
| Value range | -8192..8191 |
| Distinct values | 16,377 |
| Modal value | -4061, share 4.70% |
| Rail share | 0.19% |
| Grades | Hp 43,105, Mp 2,393, Lp 1,977, Ms 322, Ls 203 |
| Pixels | all 36; calibration pixel 12 is 5.1% |
| Aggregate SHA-256 (index order) | `904672c711a27231f7a8f6f101f274214f52f3dba6d9a5458adba73c9b0a3931` |
| Strict v2 | STRONG: best_bf 3.11, top op `zl.delta_int`, gap +17.31%; nearest is phastCons124way u16 at fdist 0.744 |
| Redundant / sibling / fill / interleave lists | all empty |

## Judge checks

- **Gate.** Ran `tools/autocollect/gate.py`: PASS, no warnings.
- **Verify.** Ran `verify.sh`: VERIFY OK. It independently re-derives all 48,000 records byte for byte and checks the index, `selection.tsv`, `SHA256SUMS`, duplicates and manifest totals.
- **Local-only build.** `build.sh` and `verify.sh` contain no network calls, and `build.sh` checks `sha256sum -c` before decoding. No credentials appear in any script.
- **Header.** Dumped the EVENTS header of a prefix myself. Confirmed the PULSEREC TFORM and comment, no TZERO/TSCAL/TNULL, the meaning of PULSEREC_MODE, ITYPE and FLG_COMPRESS/COMPDATA, and that TTYPE36 sits out of order at the end of the header (handled, since the walker looks columns up by index).
- **Samples.** Decoded samples with `struct`:
  - per-observation baselines are -4075.5..-4058
  - the 8|1024|8 junctions are continuous (median |delta| 1/1 ADU versus 2 inside)
  - 97% of records are positive-going
  - about 3.5% of records touch a rail
  - no duplicates, and no identical 200-sample prefixes in a 1/3 subsample
- **Raw prefix fields.** Read them directly:
  - the first 800 rows cover about 343-465 s of observation start (3,055 s in one observation)
  - PSP_ID 0-3 are evenly represented
  - CTMULT is 0 throughout
- **Amplitudes.** Peak heights above baseline on a 1/4 subsample: 68% at 4-5 kADU (about 6 keV, a calibration-line-like population spread over all pixels), 15% below 1 kADU (small triggers), 2.8% saturating. The records are a mix of pulse origins, not only target photons. All are the same PSP pulse capture, on one unit and one sampling lattice.
- **PROC_STATUS caveat.** 155 kept rows (0.32%), all in obs 201044010, carry PROC_STATUS bit 16 with NaN TIME/TRIGTIME. Their S_TIME is valid and their waveforms match normal rows, so this is a time-assignment failure, not corrupted samples. Tolerated.
- **Rights.** Fetched the ISAS/JAXA data policy and the DARTS `darts:xrism-data` page. Both quotes match the manifest, and the dataset scope includes Resolve unfiltered event files.
- **Novelty.** `novelty.py --url` crashes on a malformed URL in some other recipe (a tooling bug). I ran the same function through a wrapper that tolerates bad URLs. Result: same host only, 13 recipes on other missions. The terms xrism, pulserec, microcalorimeter and pxpr match only this candidate. `--type/--instrument/--archive` return 0/0/0.
- **Known limitations.**
  - Records come only from the start of each observation (the bounded-prefix subset).
  - `download.sh` fails if HEASARC reprocesses a pinned file; the fix is to re-run `discover.sh`. This is intended pinning behaviour.
