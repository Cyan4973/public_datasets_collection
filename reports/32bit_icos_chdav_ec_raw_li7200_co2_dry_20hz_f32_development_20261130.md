# ICOS CH-Dav raw 20 Hz LI-7200 CO2 dry mole fraction float32 development

## Outcome

Accepted `icos_chdav_ec_raw_li7200_co2_dry_20hz_f32`. It is the first raw high-rate gas-analyser scalar in the corpus: the 20 Hz `CO2_DRY` signal that eddy-covariance flux processing starts from, before despiking, averaging or flux computation. The only same-domain family is `tern_ozflux_l3_eddy_covariance_fluxes_f64`. That family holds 30-minute L3 fluxes at 64 bits, a different quantity, aggregation level and width. Novelty kind: new quantity, from a source never mined before (ICOS Carbon Portal).

## Source and rights

- Source: ICOS Carbon Portal. The objects have specification `etcEddyFluxRawSeriesCsv` ("ICOS ETC Eddy Flux Raw ASCII daily archive") for station `ES_CH-Dav` and were resolved via `https://meta.icos-cp.eu/sparql`. At probe time it listed 3,074 CH-Dav daily archives (2018-05-29 to 2026-11-29).
- Pinned objects: the 12 archives `CH-Dav_EC_2025MM15_L01_F05.zip`. Each is pinned by object id (PID `11676/<id>`), byte size and SHA-256, taken from the metadata `hash` field, in `scripts/resources.tsv`. Total download: 889,080,654 bytes.
- Licence: "ICOS CCBY4 Data Licence", `baseLicence` https://creativecommons.org/licenses/by/4.0, stated in `references.licence` of every object's metadata JSON. `download.sh` re-checks this for every object. The licence page <https://data.icos-cp.eu/licence> allows derived products and redistribution, commercial use included, with attribution and the exact PID citation.
- The specification comment "please consult ICOS ETC and station PI before using this data" is a courtesy request. CC BY 4.0 permits no added restrictions.
- Access: anonymous. The click-through only sets the cookie `CpLicenseAcceptedFor=<object id>`, which `download.sh` sends explicitly. No account or credentials are involved.
- Attribution: ICOS RI, ICOS ETC and the CH-Dav station team (ETH Zurich, WSL). The README carries the per-PID citation.

## Shape and conversion

- Natural record: one ICOS ETC half-hour raw file `CH-Dav_EC_YYYYMMDDhhmm_L01_F05.csv`, a member of the daily ZIP, named by period end. One sample is its `CO2_DRY` column in row order.
- Decode: `zipfile` (CRC-checked), then ASCII `csv.reader` with a quoted header, then `CO2_DRY` located by name in every member, then `float(token)`, then `struct.pack('<f')`.
- Row checks: every row must have the header's field count and a `TIMESTAMP` inside the member's half-hour window.
- Source tokens are 6-significant-digit decimals (e.g. `423.365`, `479.462`). Float32 holds them exactly at the 3-decimal level (ULP about 3–6e-5 in the 256–1024 range).
- Missing-value policy, shared by build and verify: empty, NaN/NA, non-finite or -9999 tokens are dropped. Members with fewer than 1,000 retained values, or with constant stored values, are skipped.
- No `GA_DIAG_CODE` screening is applied: the values are the instrument output as published.
- Other columns (U, V, W, T_SONIC, H2O, diagnostics) are not emitted.

## Accepted output

- Archives: 12. Eleven hold 48 members. 2025-08-15 holds 36, because the station record stops at 17:50:39.70 and its `1800` member is partial (24,794 rows).
- Primary samples: 564 (none skipped)
- Primary values: 20,291,789 (0 dropped tokens, 0 non-increasing timestamps)
- Primary bytes: 81,167,156
- Value counts: 35,998 (442 members), 35,999 (121), 24,794 (1); median 35,998
- Stored range: 421.852 to 540.659 µmol/mol
- Aggregate decoded SHA-256: `35d9613b2f5c2600b4af0f3dba1909e66c837b944af6b6bdf8d3fd0b7b5d73d9`
- zlsim breadth: OK, own ratio 3.357.
  - The nearest feature neighbour is `openneuro_ds004212_things_meg_ctf_i32` (distance 0.0491), with loss 0.434, so it is not compression-equivalent.
  - The compression-equivalent families all lie beyond the 0.05 distance threshold: `fingrid_nordic_grid_frequency_10hz_f32` (0.068), downstream `power_voltage` (0.077), RWTH battery voltage (0.079), NIST EBSD (0.085).
  - Mode share 0.0026; no fill warnings.

## Judge checks

- **Mechanics:** `gate.py staging/icos_chdav_ec_raw_li7200_co2_dry_20hz_f32` PASS, no warnings.
- **Reproducibility:**
  - I re-ran `verify.sh`: ok, 564 samples, aggregate sha256 identical to the build stats.
  - `build.sh` and `verify.sh` contain no network calls and read only `.data/downloads/<id>/`.
  - The download log shows all 12 archives validated (metadata licence, size, SHA-256, ZIP magic, member list).
- **Bytes (stdlib struct):**
  - 13 samples across all 12 days, then a scan of all 564.
  - Every value sits on the 0.001 lattice. Exponent is 135 throughout, plus 25 values at 136 in one June sample.
  - Per-member sd 0.15–13.6, distinct values 1.9k–18k, lag-1 autocorrelation 0.90–0.999.
  - Zero-delta fraction ≈0.3% equals the equal-pair fraction, so there is no 10 Hz upsampling.
  - Longest equal run is 8; maximum mode share is 0.0036. All sha256 are unique.
  - Raw CSV tokens from three members (Mar 10:00, the partial Aug 18:00, Dec 12:00) match the stored float32 with 0 mismatches.
  - `GA_DIAG_CODE` is 8191/8190 throughout.
  - Per-day level offsets: about 423–433 in Jan/Feb/Dec, about 446–472 in Mar–Nov. This is consistent with analyser calibration offsets in raw output. It is disclosed in the README and stays within one unit, exponent band and tick lattice, so homogeneity holds.
- **Rights:** I read the `references.licence` fields of all 12 metadata JSONs myself and fetched the licence page. No credentials appear in any script. There is no personal data in the payload.
- **Novelty:** I ran `novelty.py` on both ICOS hosts and on the distinctive terms, plus the `--type/--instrument/--archive` breadth keys (0/0/0). There are no ICOS, LI-7200 or raw gas-analyser hits in `datasets/`, the registry, the ledger or downstream. The 'icos' and 'davos' hits are unrelated.
- **Volume:**
  - 564 natural samples, 81 MB, from 889 MB downloaded (≈9% extraction).
  - The poor ratio is tolerable: the kept signal is large and the source has no column projection.
  - A bounded one-day-per-month subset of a ~230 GB population is a coherent cap near the downstream ~100 MB target.
