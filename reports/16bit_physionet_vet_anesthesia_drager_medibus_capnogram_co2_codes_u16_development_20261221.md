# Veterinary anesthesia MedibusX capnogram uint16: development report

## Outcome

Accepted `physionet_vet_anesthesia_drager_medibus_capnogram_co2_codes_u16`.

The family is the airway CO2 waveform (capnogram) of dogs and cats under general anesthesia. It comes from a Dräger Atlan A350 anesthesia workstation over the MedibusX protocol, was logged by VitalRecorder, and is kept as the publisher's native uint16 codes.

The only other capnogram waveform in the corpus is `physionet_bcn_sicu_intellivue_capnogram_co2_f32`. It differs in almost every respect: human ICU patients, Philips IntelliVue, float32, 62.5 Hz, continuous recording, and a different PhysioNet archive. No capnogram waveform exists at 16 bits locally or downstream. Strict v2 measured STRONG: the nearest family is `wa_fuelwatch_station_daily_ulp_price_u16`, at fdist 0.4175.

## Source and rights

- **Source:** PhysioNet `veterinary-vitals-anesthesia` 1.0.0 (released October 2026), `https://physionet.org/files/veterinary-vitals-anesthesia/1.0.0/`. Access is open and anonymous, and the server redirects to PhysioNet's open S3 bucket.
- **Subjects:** 226 anesthetic cases (191 dogs, 35 cats) in 241 `.vital` files. Timestamps are shifted to 2000-01-01 and animal identifiers are not released. There are no human subjects.
- **License:** CC BY 4.0.
  - `LICENSE.txt` (14,842 B, sha256 `9a78e7f22742dde9f66ae235ec793ba2212019dc4d0ced75c4da09ced0b35fb2`) is the full legal text of the "Creative Commons Attribution 4.0 International Public License". It is listed in the pinned `SHA256SUMS.txt` (20,496 B, sha256 `93aaef25…130645`).
  - The project page states: "Anyone can access the files, as long as they conform to the terms of the specified license". There is no data use agreement.
- **Download:** 42 pinned `.vital` files, 139,240,628 B. Each file is pinned by size and sha256 in `sources.tsv` (sha256 `5c2afec9…bda5c`).

## Shape and conversion

- **Natural record:** one `.vital` record file. The sample is the complete MedibusX `CO2` waveform track of that file.
- **Selection:** every file whose publisher `track_inventory.csv` lists `MedibusX/CO2`, wave, 50.0 Hz, mmHg. There are 42 such files, which is all of them. The 16 files at 62.5 Hz (all 5-x cases) are excluded: their sampling rate and burst pattern differ, so they form a separate regime.
- **Decode:** pure stdlib.
  - The decoder streams the gzip, checks the `VITA` header, and parses the packets.
  - Devinfo packets map the device id to the name `MedibusX`. Exactly one `CO2` track must sit on that device, with rectype 1, recfmt 6 (u16), 50 Hz, gain 120/4095, offset 0 and unit mmHg.
  - Rec packets are stable-sorted by dt, and exact re-emissions are skipped. None occurred in the 42 files.
  - The u16 codes are copied verbatim, with no scaling, resampling, gap filling or dedupe of held repeats.
- **Burst structure:** native to the source. The workstation link stores the wave in bursts of about 6–12 s (about 380 values) every 90–100 s, so coverage is 7.3–12.0% of the track span and there are 2,536 bursts in total. Each sample concatenates its bursts in time order. Burst boundaries are documented discontinuities, and no timestamps or fill are emitted.
- **Keep rule** (re-derived by verify):
  - at least 1,500 values;
  - at least 20 distinct codes;
  - at least 5% of codes ≥ 683 (20 mmHg);
  - mode share below 0.8.

  Exactly two files fail it: 8-15-2 (810 values, one code) and 8-8-2 (1,650 values, one code). Both are idle second segments.

## Accepted output

| Measure | Value |
| --- | --- |
| Source files validated | 42 |
| Dropped | 2 (`fewer_than_1500_values`: 1, `fewer_than_20_distinct`: 1) |
| Primary samples | 40 |
| Primary values | 968,130 |
| Primary bytes | 1,936,260 (1.4% of the download) |
| Smallest sample | 2,040 values |
| Median sample | 23,385 values |
| Largest sample | 54,690 values |
| Code range | 0..2456 (0–72 mmHg; per-file maxima 1,001–2,456) |
| Distinct codes per file | 323–1,016 |
| Mode share per file | 0.035–0.29 (pooled 0.093) |
| Zero share | ≤ 0.003 |
| Held-repeat share | 0.29–0.70 |
| Aggregate SHA-256 of samples in sorted path order | `a79a79c3fdb251f0924d52bab6d756cbfff1639dc9c45bab36f7feaf5d4379a9` |

- Format: little-endian uint16.
- Strict v2: STRONG.
  - best_bf 4.61, top op `zl.range_pack`, gap_pct 0.12.
  - Nearest family `wa_fuelwatch_station_daily_ulp_price_u16`: fdist 0.4175, d_bf 0.635, c_top3 0.661.
  - No redundant, sibling, fill or interleave flags.

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **Verify:** I ran `verify.sh` myself and it succeeded: 40 samples, 968,130 values, 1,936,260 bytes, and the drop counts match `ingest_stats.json`. The verifier uses its own gzip/sequential reader and matches the builder's output byte for byte.
- **Local-only build:** `build.sh` reads only local `.data/downloads`. There is no network code and there are no credentials anywhere in the build or verify path.
- **Burst structure is native:** I wrote a separate packet scanner and ran it on 8-21 and 5-28. MedibusX/AWP has exactly the same packet counts and bursts as MedibusX/CO2 (124 and 106 bursts, median gaps 92 s and 97 s). The SNUADCM ART/ECG/PLETH waves cover 100% of the span. The low coverage is a property of the source, not a parser loss.
- **Values:** I decoded the samples with `struct`.
  - Breath cycles are clear: baseline, upstroke, plateau, downstroke. Per file, p10 is 0.15–1.26 mmHg and p90 is 25.5–43.8 mmHg, which is physiologically plausible for small-animal anesthesia.
  - Codes within any stretch of time step by 2/3 on a ~2.56-code sub-lattice (source resolution about 0.075 mmHg). Some files show a 1-code lattice offset shift in one segment. Scale, unit and resolution stay the same, so the family is still homogeneous.
- **Duplication:** all 40 sample hashes are unique. Only 4 of 28,114 non-constant 30-value packets recur across files, all coincidental near-baseline packets. The split-case files do not overlap in dt.
- **Selection:** complete. The inventory has exactly 42 MedibusX/CO2 waves at 50 Hz (all pinned) and 16 at 62.5 Hz (excluded).
- **Rights:** I hashed the local LICENSE.txt and it matches SHA256SUMS.txt; it is the CC BY 4.0 text. The project page confirms open access and CC BY 4.0, with no data use agreement.
- **Novelty:**
  - `novelty.py --url` found no match.
  - `--type capnography_co2_waveform` found only the f32 IntelliVue family.
  - There is no instrument-line or archive match.
  - Label: new content in a known modality, even though the archive, instrument and species are new.
- **Volume:** small in absolute terms, but it is the entire homogeneous 50 Hz population. The material is raw native waveform, not an aggregate, and the 139 MB download is not oversized. Comparable accepted families exist: 147 of 1,313 audited families have less than 3 MB of primary bytes.
- **Possible follow-up:** the 62.5 Hz group (16 files, about 28% coverage) could only become a separate, separately justified recipe. It must not be merged into this one.
