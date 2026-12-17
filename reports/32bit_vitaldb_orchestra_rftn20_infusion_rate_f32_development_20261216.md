# VitalDB Orchestra remifentanil 20 ug/mL infusion rate float32 development

## Outcome

Accepted `vitaldb_orchestra_rftn20_infusion_rate_f32` from the VitalDB open dataset (Seoul National University Hospital, non-cardiac surgery).

Each sample is the remifentanil (20 ug/mL syringe) infusion rate in mL/h for one surgical case. The rate is commanded and reported by the Fresenius Kabi Orchestra Base Primea target-controlled-infusion (TCI) workstation and recorded by Vital Recorder (track `Orchestra/RFTN20_RATE`).

This is a drug-delivery actuator rate, not a physiological signal. The trace is piecewise-constant:
- exact zeros while the pump is idle;
- bolus or fill plateaus at 400, 500 or 1,200 mL/h;
- small model-driven maintenance steps about every 10 s.

No infusion-pump or drug-delivery rate family exists in the local or downstream corpus at any width. The only accepted VitalDB recipe is `vitaldb_solar8000_etco2_mmhg_u8`, an 8-bit integer capnometry trend with different track objects and a different quantity. Novelty kind: new quantity. Measured breadth (Strict v2): STRONG.

## Source and rights

- **Source:** VitalDB open-dataset Web API (`https://api.vitaldb.net/`), static S3/CloudFront objects last modified 2023-01-21.
- **Track index** `https://api.vitaldb.net/trks`: 13,857,879 bytes, sha256 `6bfda7ac524f2f219673b893e7d62e526c45e8f2daa02c47fc4442e613efd0bd`. This is the same snapshot as the ETCO2 recipe.
- **Per-case objects** `https://api.vitaldb.net/<tid>`:
  - 4,773 objects, 317,556,218 bytes.
  - Each is pinned in `sources.tsv` (sha256 `0f8ddee50c68bc19bde9a9bf0b6da7f406ef56b43c352e975b9b9fab6c707334`) by caseid, tid, size and MD5 (= single-part S3 ETag).
  - A per-file sha256 is written to the download ledger.
- **License:** CC BY 4.0. vitaldb.net/dataset states: "The dataset will be released to Users under a Creative Commons Attribution 4.0 International (CC BY 4.0) license". It permits use "for any purpose, even commercially", and requires credit and no re-identification. The PhysioNet copy is also CC BY 4.0.
- **Citation:** Lee HC et al., Scientific Data 9, 279 (2022).
- **De-identification:** the provider de-identified the data under SNUH IRB H-1408-101-605. Only the anonymous caseid and the rate values are emitted.

## Shape and conversion

The natural record is one surgical case's complete `Orchestra/RFTN20_RATE` track. Only that exact track is selected. These are excluded:
- `RFTN50_*` (different syringe concentration and scale);
- `PPF20_*` (a different drug);
- `RFTN20_VOL` (a dense cumulative curve);
- `RFTN20_CE/CP/CT` (simulated concentrations).

Each object is a gzip CSV with the header `Time,Orchestra/RFTN20_RATE`. The CSV prints the stored float32 value as a double repr (for example `32.79899978637695`).

- Every value is checked to round-trip exactly through binary32; the build fails otherwise. All values passed, so nothing was rounded or widened.
- Values are written as `<f` in stored row order.
- Time is not emitted and gaps are not filled.

Cleaning policy, implemented in `build.sh` and independently re-derived in `verify.sh`:
- A row identical to the row before it (same Time and value tokens) is an export duplicate and is collapsed: 45,705 rows in 50 cases. Case 5595 alone has 17,416, a doubled export.
- There are 0 blank and 0 invalid tokens.
- A case is dropped if it has fewer than 1,000 values (31 cases) or a zero share above 0.5 (268 mostly idle-pump cases). No case was constant or a byte duplicate.

## Accepted output

- Source cases decoded: 4,773 of 4,773 (59,079,518 data rows)
- Primary samples: 4,474
- Primary values: 56,444,149
- Primary bytes: 225,776,596
- Values per case: minimum 1,001, median 10,721, maximum 84,931
- Zero share: 0.181 over the population, 0.180 median per case
- Mode share per case: median 0.18, p95 0.42, max 0.81
- Distinct values per case: median 720. Change fraction: median 0.066.
- Cadence by median dt: 4,321 cases at 1.5 s or less, 148 at 1.5-5 s, 5 at 5 s or more
- Range: 0 to 538,976.25. Four cases contain one isolated glitch row above 1,500 mL/h each (1655, 2679, 3549, 1113); they are kept as stored.
- Aggregate sha256 of the sample sha256s: `08b6ca4ae0a13692f2207d4dc733c6d8265d193ea62f9e7228f6f5fcc21b0882`

## Judge checks

- **Gate:** `gate.py` PASS with no warnings (4,474 samples, median 10,723 values, width 32).
- **verify.sh:** the judge re-ran `verify.sh`; it exited 0. Its independent csv/array parser re-derived every sample byte-for-byte, plus the aggregate hash, drop counts and manifest totals.
- **build.sh:** uses only local `sources.tsv` and `tracks/`.
- **Download log:** 4,773 objects fetched, 0 invalid payloads or curl failures, `check-downloads ok`.
- **Bytes, 8 inspected cases (first, middle, last, 5 random):**
  - 0 NaN and 0 negative zero; 100% of values on the binary32 rounding of a 0.001 decimal.
  - Exponents span 126-137.
  - Run lengths of about 12 at 1 s cadence match the Orchestra TCI update interval.
  - Plateau values are 400, 500 and 1,200 mL/h.
- **Bytes, population scan (all 56.4M values; lattice and f16 checked on a 1/9 subsample of 6.44M):**
  - Lattice share 1.0.
  - f16-exact share 0.189, about the zero share, so non-zero rates are not f16-representable.
  - 81% of values use the low 16 mantissa bits.
  - Only 4 values exceed 1,200.
  - The glitch rows were each confirmed as isolated single-row spikes.
- **Near-duplicates:** hashed 24-value windows of the run-value sequence (zero and plateau windows excluded) found 0 shared windows between any two cases.
- **Raw CSV:** inspected for case 2, the duplicate-heavy case 5595 and the non-monotonic case 1775. The duplicate collapse and stored order are correct.
- **Rights:** the judge fetched the license page; its CC BY 4.0 text covers the API data.
- **Credentials and personal data:** none in any script; no personal fields.
- **Novelty:** `novelty.py` crashed on a malformed URL belonging to another recipe, so it was run through a /tmp wrapper.
  - URL overlap is only with the accepted u8 ETCO2 recipe, which uses different objects.
  - 'remifentanil', 'infusion', 'syringe' and 'rftn20' returned no hits outside this recipe; 'orchestra' matched only an unrelated Azure Functions recipe.
  - The type, instrument and archive breadth keys each have 0 members.
- **Strict v2:** STRONG. The nearest is `hf_uavsead_px4_actuator_controls_f32:px4_actuator_thrust_f32` (fdist 0.626, d_bf 5.9%, c_top3 0.61, not a clone). No redundant series, sibling clones, fill warnings or interleave warnings.
- **Homogeneity note:** 153 cases (3.4%) were recorded at a slower or event-driven poll interval. This is the same device quantity and lattice, with shorter runs, and is not a separate regime.
