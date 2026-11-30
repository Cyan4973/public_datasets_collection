# PhysioNet gaitndd raw FSR under-foot force signals (int16)

This recipe collects the raw foot-force signals of the PhysioNet Gait in
Neurodegenerative Disease Database 1.0.0 (Hausdorff et al.). Force-sensitive
resistors (FSRs) placed in the shoes recorded the force under each foot at
300 Hz during a 5-minute walk.

- Subjects: 64 (15 Parkinson's disease, 20 Huntington's disease, 13 ALS,
  16 healthy controls).
- Files: one left-foot file (`.let`) and one right-foot file (`.rit`) per
  subject.
- Samples: each signal file becomes one sample. It holds the 90,000 stored
  signed 12-bit WFDB format-212 codes, sign-extended to little-endian int16
  and otherwise unchanged.

- Realized output: all 128 files pass the keep rule, giving 128 samples x
  90,000 values = 11,520,000 values and 23,040,000 bytes. Codes span
  -2048..1103.
- Download: 17,456,109 bytes. That is 128 x 135,000 B of signal files, plus
  64 headers, RECORDS, SHA256SUMS.txt, and the landing page.

## Material

- **Quantity.** Each value is a 12-bit ADC code from an FSR footswitch. The
  PhysioNet description says its output is "roughly proportional to the
  force under the foot".
- **Waveform.** The signal alternates between a low swing-phase baseline
  (around -1900, near the negative end of the 12-bit range) and stance-phase
  plateaus as the foot loads and unloads. There is about one stride per
  second.
- **Units and gain.** Headers give no units, and the values are
  uncalibrated.
  - 38 records declare gain 1000 and 26 declare gain 3000. Both feet of a
    record always share the same gain.
  - Over the full population (median over files, from `by_header_gain` in
    `filtered/<id>/ingest_stats.json`), the raw code distributions match
    across the two gains:

    | Gain | files | median min | median p5 | median p50 | median p95 | median max | median distinct |
    |---|---|---|---|---|---|---|---|
    | 1000 | 76 | -1956 | -1899 | -176 | 404 | 599 | 2515 |
    | 3000 | 52 | -1942 | -1894 | -85 | 508 | 624 | 2431 |

  - The gain is therefore header labelling of one 12-bit code lattice from
    one sensor setup, not a different regime. (The 8-record author probe
    had shown the same thing.)
- **Homogeneity.** One database, one sensor type, one acquisition protocol,
  300 Hz, 12-bit format 212. Left and right feet are the same quantity. The
  disease groups are cohorts measured the same way.
- **Not collected:**
  - the `.ts` derived stride-interval tables;
  - `subject-description.txt` (age, gender, height, weight, speed and
    severity, never fetched);
  - the example figures;
  - the old `<record>.hea-` backup headers.

## Missing values, rails and dominance

- **-2048.** This is the WFDB format-212 invalid code, and also the negative
  end of the 12-bit range. In these files it shows up where the swing
  baseline is clipped.
  - It is kept in place as stored and counted per file (`invalid_count`).
  - A header initial value of -32768 is WFDB's in-memory invalid marker. It
    is accepted as matching a stored first value of -2048.
  - Realized: 30,704 values of -2048 in 13 of 128 files (0.27% of all
    values). als5 right holds 26,546 (29.5%, its mode), hunt13 right 2,251
    (2.5%), park14 right 1,897 (2.1%). In the other 10 files it is a single
    first value.
- **Keep rule.** A file is excluded whole if any of these holds:
  - more than 50% of its values are -2048;
  - one code holds more than 50% of its values;
  - it has fewer than 256 distinct codes.

  At least 100 of the 128 files must survive. Nothing inside a kept file is
  removed or altered.
- **Mode share.** Per-file mode code and share are in the index rows and
  in the ingest stats. The ingest stats also give the maximum mode share
  over kept files. Realized, the largest mode shares are:
  - 29.5%: als5 right, at -2048 (bottom rail);
  - 21.0%: control13 right, at 986 (its maximum: stance-phase plateau
    saturating at the top);
  - 9.5%: park11 right, at 987 (one below its maximum of 988, also top
    saturation);
  - 3.9% or less for the other 125 files.

  Nothing was excluded. Distinct codes per file range from 1,723 to 2,969.

## Conversion

For each 3-byte group `b0 b1 b2`:

- `A = b0 | (b1 & 0x0F) << 8`
- `B = b2 | (b1 & 0xF0) << 4`

Each is sign-extended at 2048 and emitted in the order A, B. Checks per
file:

- the 16-bit sum must equal the header checksum;
- the first value must equal the header initial value;
- the file size must be 135,000 B;
- the SHA-256 must match both the pin and the release `SHA256SUMS.txt`.

## Scripts

- `download.sh` fetches the pinned files, resuming partial `.part` files.
  - Every file must match its size and SHA-256 pin, which come from the
    release `SHA256SUMS.txt`, itself pinned.
  - The landing page must contain the access-policy sentence, the ODC-By
    1.0 license name and the FSR description.
  - `scripts/gaitndd_download_check.py` checks every header's geometry
    (2 signals, 300 Hz, 90,000 frames, format 212, 12-bit, ADC zero 0,
    left-foot/right-foot) and checks that RECORDS lists exactly the pinned
    records. It then writes `download_inventory.json`.
- `build.sh` (`scripts/gaitndd_build.py`):
  - self-tests a byte-mask decoder against the independent synthetic
    encoder in `scripts/gaitndd_synth.py`;
  - decodes and validates all 128 files;
  - applies the keep rule;
  - writes samples, `index/<id>/samples.jsonl` and
    `filtered/<id>/ingest_stats.json`.
- `verify.sh` (`scripts/gaitndd_verify.py`):
  - uses its own regex header tokenizer and its own decoder, which reads
    each 3-byte group as a 24-bit little-endian word;
  - self-tests on synthetic data;
  - recomputes statistics from a 4096-bin histogram and re-applies the keep
    rule;
  - compares sample bytes, every index field, ingest stats, keep/exclude
    lists, manifest totals, stray files and payload uniqueness;
  - rejects constant samples.

## License

Open Data Commons Attribution License v1.0 (ODC-By 1.0). The project page
says: "Anyone can access the files, as long as they conform to the terms of
the specified license. License: Open Data Commons Attribution License v1.0".

Cite:

- Hausdorff JM et al., J Appl Physiol 88:2045-2053 (2000);
- the standard PhysioNet citation (see `manifest.toml`).

## Novelty and risks

- **Novelty.** This is the first plantar or foot-force signal family in the
  corpus.
  - `novelty.py` finds no gaitndd, footswitch, plantar or FSR matches in
    recipes, registry or downstream.
  - The only force-type family is `figshare_fukuchi_forceplate_c3d_f32`,
    which holds 32-bit lab force-plate analog data.
  - `physionet_pmd_vista_fsa_pressure_map_u16` holds bed pressure-map
    images, a different modality.
- **Risks.**
  - Modest volume (~23 MB).
  - The smooth 12-bit waveforms may sit close, compression-wise, to other
    smooth clinical i16 waveforms (BIDMC respiration, CHARIS ICP) or to the
    SnowMicroPen force i16 family. Only zlsim can settle this.
