# Harvard Dataverse YIQIBU voltage-clamp membrane-current int16 development

## Outcome

Accepted `dataverse_yiqibu_voltage_clamp_current_i16` after one repair cycle. The repair excluded five cropped re-saves found by a full-data partial-overlap check.

Each sample is one complete gap-free whole-cell voltage-clamp recording. The values are the amplifier's primary current output (`Im_primary`, pA), stored as native signed 16-bit Digidata ADC codes in Axon ABF 1.84 files. This is the corpus's first voltage-clamp membrane-current family at any width. The only other intracellular family, `dandi_000020_patchseq_current_clamp_f32`, holds current-clamp membrane potential in float32. The measured breadth verdict is OK: the nearest family is `nasa_heasarc_batse_cont_counts_i16` at distance 0.068.

## Source and rights

- Source: Harvard Dataverse doi:10.7910/DVN/YIQIBU ("AHA SDG", Carie Boychuk), version 1.0, released 2024-04-19. The deposit has 1,378 files, 930 of them `.abf`.
- Material: raw pCLAMP recordings behind Littlejohn et al. 2019 (J Neurophysiol 122:2130-2141) and Boychuk et al. 2019 (Sci Rep), on mouse dorsal vagal complex slices under GABA-A pharmacology (control, bicuculline, THIP, CNO, kynurenate, washout).
- License: CC0 1.0 (`rightsIdentifier: CC0-1.0`), declared in both the pinned version JSON and the live dataset API, with `termsOfUse` null. All files have `restricted: false`.
- Access: anonymous access API (`/api/access/datafile/<id>`), which answers with a 303 redirect to a presigned S3 URL. 174 datafile ids are pinned with size and Dataverse MD5.
- Only `.abf` recordings are fetched. The deposit's third-party PDFs and personal documents are never downloaded.

## Shape and conversion

One ABF file is one sample, at the natural boundary of one acquisition. `scripts/abf1.py` is a pure-stdlib ABF1 header parser with a synthetic self-test. It reads the 6144-byte header, then copies `lActualAcqLength` int16 codes from `lDataSectionPtr*512` unchanged. The codes are already little-endian, and nothing is scaled, filtered or resampled.

Files are selected on header fields, not names:

| step | files left |
|---|---|
| non-auto-named `.abf` | 413 |
| ABF1 1.83/1.84, gap-free, 1 channel, int16, 100 us, `Im_prim*`, `pA` | 242 |
| single gain 0.0305176 pA/code (telegraph gain 20) | 188 |
| recording identity: drop `*filtered*` re-saves, unlabelled files, data-section copies | 179 |
| no partial overlap, raw and delta 64-byte anchor keys (repair 1) | 174 |

The gain chain in every kept header is identical: 10 V / 32768 / (0.5 mV/pA x 1 x 1 x 20). The telegraphed amplifier lowpass is 3 kHz for 158 files and 1 kHz for 16. The lattice and generation process are the same, and the README documents the split.

## Accepted output

- Primary series: `voltage_clamp_im_i16` (int16, little-endian, native)
- Samples: 174 (93 Boychuk et al. 2019, 81 Littlejohn et al. 2019), about 36 recording dates, about 76 cells
- Values: 216,601,175
- Bytes: 433,202,350
- Sample length: minimum 600,040, median 1,201,172, maximum 5,998,204 values
- Distinct codes per sample: 809 (min), 3,952 (median), 20,847 (max)
- Rail codes (|code| >= 32766): present in 6 files, worst 626 values (0.052%) in `20515-2-bic`
- Download: 434,296,320 ABF bytes plus a 936,552-byte version JSON

## Judge checks

- `gate.py` PASS with no warnings. I ran `verify.sh` myself and it passed: 174 samples, 0 shared overlap keys among 850,804 raw and 656,950 delta keys, and every sample byte-identical to its ABF data section under an independent header decoder.
- Confirmed `build.sh` reads only the local version JSON and the downloaded ABF files. `download.sh` is curl-only and stall-bounded, and it checks size, MD5 and header for every file.
- Byte inspection of 11 samples with `array`/`struct`:
  - Holding offsets run from -44 to +105 pA.
  - Noise SD is 90-140 codes at 3 kHz and lower at 1 kHz, with synaptic-event excursions.
  - gcd is 1 and odd/even is balanced, so the lattice is the full 16-bit one.
  - No run of identical values is longer than 25, and code 0 is at most 0.05% of a trace.
  - Mode codes recurring across files (630, 1784, 822) are ADC differential non-linearity, a genuine instrument trait.
- Header survey of all 174 kept files: one version (1.84), one gain chain, physical channel 0, pA units. The filter split is 158 at 3 kHz and 16 at 1 kHz.
- Hidden-copy check beyond the recipe's exact-match rule: a phase-searched cross-correlation of 2000-sample block-mean differences over all 435 same-date pairs. A synthetic 9-tap filtered and cropped copy scored 0.998 at the correct lag; the best real pair scored 0.676 over a short overlap. No filtered or cropped re-saves remain. The unusually smooth 3 kHz-labelled session 70716 is not a copy of any kept file.
- Rights: opened the pinned JSON and the live API (CC0-1.0, unrestricted). No credentials in the scripts and no personal data in the samples.
- Novelty: `novelty.py` found 0 matches for the measurement type, instrument line and archive. The URL matched only the same host (an unrelated LCLS dataset). The vocabulary's intracellular_ephys entry holds only the 32-bit current-clamp DANDI family.
- Documentation nit, not blocking: the README's channel-name counts (`Im_primaJ` 153, `Im_primaJB` 26) are from before the repair. The kept set has 151 and 23.
