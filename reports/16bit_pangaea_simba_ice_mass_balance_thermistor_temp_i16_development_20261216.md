# PANGAEA SIMBA ice mass-balance buoy thermistor-chain temperature int16 development

## Outcome

Accepted `pangaea_simba_ice_mass_balance_thermistor_temp_i16` after one repair cycle.

The family holds the in-situ temperature profiles of autonomous SAMS SIMBA-type sea-ice mass-balance buoys. Each buoy hangs a vertical chain of 108–270 digital thermistors (DS28EA00-type, 0.0625 degC LSB) through the air, snow, sea ice and upper ocean. The values are stored as the sensors' native 1/16 degC integer words.

The first judge round found that 5.41% of emitted values were stale, frozen-chain telemetry: whole profiles byte-identical to the previous row. 2019T59, for example, repeated one profile 1,200 times. The repair drops consecutive identical code-vector rows in both build and verify, using independent implementations.

Novelty: the corpus has no sea-ice thermistor-chain or ice-mass-balance family at any width. In-situ ocean temperature profiles do exist (`argo_gdac_ctd_profiles_f32`), so the novelty is a new source and instrument rather than a new modality. Strict v2 breadth is STRONG: nearest fdist is 0.3803 (`skadi_srtm_hgt`) and the Transformer gap is −10.04%.

## Source and rights

- Source: PANGAEA "Temperature measurements from SIMBA-type sea ice mass balance buoy <name>" and "Temperature measurements from the sea ice mass balance SIMBA <name>" datasets. They are AWI meereisportal 2012–2022 buoys, MOSAiC, Chinese PRIC landfast-ice buoys (DS20xx, ZS20xx) and NPI buoys.
- Discovery: PANGAEA search JSON on 2026-12-16 returned 104 hits. 96 match the title pattern exactly; these are pinned by DOI in `datasets.tsv`, together with each dataset's PANGAEA "data points" count and its probe-time Content-Length.
- Access: anonymous `https://doi.pangaea.de/10.1594/PANGAEA.<id>?format=textfile`. Downloaded bytes: 141,551,687 (96 files, 116 KB–4.2 MB each).
- Integrity: PANGAEA publishes no checksums, so `download.sh` records the size and SHA-256 of each file in a ledger, and build and verify check it. As a semantic pin, the count of non-empty non-geocode cells in each file must equal its pinned PANGAEA data-point count.
- License: CC-BY-4.0. Every one of the 96 downloaded textfile headers carries `License: Creative Commons Attribution 4.0 International (CC-BY-4.0) (URI: https://creativecommons.org/licenses/by/4.0/)`. This is a per-dataset license on the exact data objects, and `simba_check.py` asserts it for each file.

## Shape and conversion

- Natural record: one buoy deployment, i.e. one PANGAEA dataset. Each sample is the full kept-profile × thermistor table in row-major order (the published layout), as little-endian int16.
- Conversion: `code = round(16 * T_degC)`, the DS28EA00 two's-complement word. A cell counts as on-lattice when `|16T − code| ≤ 0.085`. This admits PANGAEA's 3-decimal and 2-decimal rounding but rejects any 1/32–1/128 multiple, which lies at least 0.125 code units from the lattice.
- Exclusions: 11 datasets are excluded (`excluded.tsv`): 2019T47/56/63/64/65/68/70/72, 2020T75/79 and ZS2013b. In each, 0.15–4.0% of cells are processed 1/32–1/128 degC values. Build and verify both re-derive the criterion over all non-empty rows.
- Missing values: empty cells (7,666) and off-lattice cells (25, all in 2020T74) become −32768. That value is also the sensor's native 0x8000 "no valid reading" word, which occurs in 8 cells. Each case is counted separately in `samples.jsonl`.
- Fault words: native sensor fault words are kept unclamped. They include the ~85 degC power-on/stuck blocks, −273/−160/−96 degC words and ±2047 degC words, about 1.6% of values in total.
- Rows dropped: 46 all-empty rows and 3,443 stale rows. A stale row is one whose emitted code vector equals the previous kept row's.

## Accepted output

- Pinned datasets: 96; emitted: 85; excluded as off-lattice: 11
- Primary samples: 85
- Primary values: 14,468,632
- Primary bytes: 28,937,264
- Smallest sample: 9,360 B (2018T7, 18 × 260)
- Median sample: 150,240 values
- Largest sample: 1,119,840 B
- Kept profile rows: 60,771; stale repeats dropped: 3,443 (827,235 values); all-empty rows dropped: 46
- Chain lengths: 240 (46 samples), 241 (31), 270 (2), and one each of 108, 120, 208, 239, 251, 260
- Distinct codes: 3,802. Top codes: −30 (8.69%), −31 (8.34%), −29 (8.10%); the sea-water freezing point
- Missing sentinel: 0.053% of values

## Judge checks

- `gate.py`: PASS, no warnings. Figures: values 14,468,632, bytes 28,937,264, samples 85, median 150,240, width 16.
- `verify.sh` (rerun by the judge): passed in 92 s. It re-derives every sample with exact `Fraction` arithmetic and its own stale-repeat drop, and requires byte equality. It also checks the index fields, the lattice-check fields, the build_stats stale total and the manifest totals, and confirms that all 11 exclusions exceed 0.1% off-lattice.
- `build.sh`: works only from `.data/downloads` and the ledger; no network calls in build or verify.
- Byte inspection (struct, all 85 samples):
  - Lattice and distribution: every sample uses the full 1/16 lattice (odd-code fraction 0.41–0.63). Each sample has 72–1,154 distinct codes, and its most common code holds at most 49% of its values.
  - Duplicates: no consecutive byte-identical rows remain, and no profile row is shared between buoys. Non-consecutive exact repeats are 0.44% of values.
  - Fault words: scattered, with no column above 90% fault.
- Residual, accepted: partial chain freezes make up about 2.1% of values (runs of 20 or more rows with at least 85% of cells unchanged). They are concentrated in three samples:
  - 2016T39: 560 rows, in which 222 of 240 sensors hold about −0.2 degC while the air sensors read about −17 degC.
  - 2015T28: 398 rows.
  - 2014T11: 218 rows, in which only 3 sensors update.

  These rows are not byte-identical and still carry live sensor values. They are genuine published "T tech" telemetry, and removing them would need an arbitrary threshold, so they were kept rather than sent back for repair.
- Rights: grep found the CC-BY-4.0 License line in 96 of 96 headers. No credential patterns appear in any script.
- Novelty:
  - `novelty.py --url doi.pangaea.de/...968184` with terms SIMBA, thermistor, "ice mass balance", DS28EA00 and "mass balance buoy" found no URL, registry or downstream hits. The term hits are unrelated (sap-flux and CTD thermistors, other "sea ice" recipes).
  - `--type/--instrument/--archive` returned 0 members for each key.
  - Strict v2: STRONG, with no redundant series, sibling clones, fill warnings or interleave warnings.
- Documentation nit, not blocking: the manifest description and `sample_axes` say "120–260 sensors", but the realized range is 108–270. The README's realized-output paragraph lists the exact chain lengths.
