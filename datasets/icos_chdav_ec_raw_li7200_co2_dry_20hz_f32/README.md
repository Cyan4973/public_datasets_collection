# ICOS ETC Davos (CH-Dav) raw 20 Hz LI-7200 CO2 dry mole fraction, float32

This recipe collects the raw 20 Hz CO2 dry mole fraction (`CO2_DRY`, µmol/mol)
recorded by the closed-path LI-7200 infrared gas analyser on the CH-Dav
eddy-covariance tower. CH-Dav is a subalpine Norway-spruce forest at Davos,
Switzerland. This is the turbulent scalar signal that eddy-covariance flux
processing starts from. It has not been despiked, averaged or flux-processed.
One sample is the `CO2_DRY` column of one ICOS ETC half-hour raw file
(`CH-Dav_EC_YYYYMMDDhhmm_L01_F05.csv`), in row order. A complete half-hour
holds about 36,000 values.

## Scope

- One station (CH-Dav), one instrument chain (sonic anemometer + LI-7200), one
  raw file format (`F05`) and one variable and unit.
- 12 daily archives: the 15th of each month of 2025. One fixed day per month
  covers the seasonal cycle within a single regime. The realized per-member
  levels lie between about 422 and 541 µmol/mol (see below).
- 11 archives hold 48 half-hour members. The 2025-08-15 archive holds only 36,
  because the station record stops at 17:50:39.70 local time, so its `1800`
  member is partial (24,794 rows). It is kept as published: it is still one
  natural raw file.
- Realized output: 564 samples, 20,291,789 float32 values, 81,167,156 bytes.
  No tokens were dropped and no member was skipped. Full half-hours hold
  35,998 values (442 members) or 35,999 values (121 members); the one partial
  member holds 24,794. Stored values range from 421.852 to 540.659 µmol/mol.
  The highest per-member maxima (517-541) fall mostly in morning half-hours
  (07:30-10:00 local file time). The lowest value per day varies from about
  422 (January, December) to about 457 (March), and the median per-member
  minimum from 423 to 468. These are raw analyser values: this recipe does not
  check whether part of that offset is instrument calibration rather than
  ambient air. Details are in `filtered/<id>/ingest_stats.json`.

Not collected: the other columns of the same files (U, V, W, T_SONIC, H2O,
analyser diagnostics). They must not be added as extra families of this
recipe.

## Source and rights

- Portal: ICOS Carbon Portal, data objects of specification
  `etcEddyFluxRawSeriesCsv` ("ICOS ETC Eddy Flux Raw ASCII daily archive").
  The archives were resolved through `https://meta.icos-cp.eu/sparql`, which
  listed 3,074 CH-Dav daily archives (2018-05-29 to 2026-11-29) at probe time.
- `scripts/resources.tsv` pins each object's id (the PID is `11676/<id>`),
  byte size, SHA-256 and member count. The SHA-256 is the base64url `hash`
  field of `https://meta.icos-cp.eu/objects/<id>`.
- Licence: the metadata JSON of every object (`references.licence`) names the
  "ICOS CCBY4 Data Licence", with `baseLicence`
  `https://creativecommons.org/licenses/by/4.0`. The licence page
  <https://data.icos-cp.eu/licence> states that "ICOS data is licensed under a
  Creative Commons Attribution 4.0 international licence". It allows derived
  products and redistribution, provided users are told the original source and
  the exact PID citation is given. `download.sh` re-checks these licence
  fields for every object.
- The object specification carries the comment "please consult ICOS ETC and
  station PI before using this data". This is a courtesy request, not a licence
  term.
- Access is anonymous. The portal's click-through only sets the cookie
  `CpLicenseAcceptedFor=<object id>`, and `download.sh` sends that cookie
  explicitly. No account is involved.

### Attribution (CH-Dav)

Data: ICOS RI, ICOS Ecosystem Thematic Centre, station CH-Dav (Davos), ICOS
Switzerland (ETH Zurich, WSL). Citation per daily archive, for example:

> Feigenwinter, I., Etzold, S., Hortnagl, L., Meier, P., Liechti, K., Stutz,
> T., Burri, S., Zweifel, R., Buchmann, N., Baur, T., Gessler, A., Hug, C.,
> Hüglin, C., Marty, M., Sutter, F., Thimonier Rickenmann, A., Trotsiuk, V.,
> Waldner, P., Wilhelm, M., Zhu, J., Zimmermann, S. (2025). ICOS ETC Eddy Flux
> Raw ASCII daily archive from Davos, 2025-01-15, ICOS RI,
> https://hdl.handle.net/11676/BVozyWrLC7crkt-qIhX-QAkC

The other 11 archives use the same citation with their own date and PID; see
`scripts/resources.tsv`. Funding acknowledged in the metadata: SERI, SNSF
ICOS-CH Phase 3 (20FI20_198227), ETH Zurich.

## Run

```bash
bash staging/icos_chdav_ec_raw_li7200_co2_dry_20hz_f32/download.sh   # ~889 MB, 12 ZIPs
bash staging/icos_chdav_ec_raw_li7200_co2_dry_20hz_f32/build.sh
bash staging/icos_chdav_ec_raw_li7200_co2_dry_20hz_f32/verify.sh
```

All scripts honour `DATA_DIR` (default `.data`) and log to
`$DATA_DIR/logs/icos_chdav_ec_raw_li7200_co2_dry_20hz_f32/`.

## Download

For each object, `download.sh`:

1. fetches the metadata JSON and checks the licence, specification, station,
   file name, size and hash;
2. fetches the ZIP with `curl -fL -C - --retry 10 --speed-limit 1024
   --speed-time 120` into a `.part` file (resumable);
3. checks the exact size and SHA-256, the `PK\x03\x04` magic, and that the
   member list equals the pinned F05 half-hour names.

Total download: 889,080,654 bytes, plus about 0.5 MB of metadata JSON.

## Conversion

`scripts/icos_ec_raw.py build`:

- Reads each member with Python `zipfile`, which checks the CRC, then parses
  it with `csv.reader`. The header fields are double-quoted.
- Re-reads the header of every member and locates `CO2_DRY` by name.
- Requires every row to have the header's field count and a `TIMESTAMP` inside
  the member's half-hour window. Files are named by period end:
  `..._202501150030_...` covers 00:00:00.05 to 00:29:59.95.
- Converts each `CO2_DRY` token with `float()` and stores it as little-endian
  IEEE float32, in row order.

Missing-value policy, shared with verify:

- Tokens that are empty, `NaN`/`nan`/`NA`, non-finite or `-9999` are dropped.
  The count per member is recorded as `dropped_missing`.
- Any other non-numeric token is fatal.
- Members with fewer than 1,000 retained values, or with constant stored
  values, are skipped and listed in `ingest_stats.json`.
- No diagnostic-code (`GA_DIAG_CODE`) screening is applied.

The probe members (9 half-hours across 9 months) contained no missing tokens
and 35,998 to 36,000 rows per full half-hour.

Index rows carry the source object id, PID, member name, first and last
timestamps, row and drop counts, the SHA-256, and min/max computed from the
stored float32 values.

`verify.sh` re-decodes every member with an independent `csv.DictReader`
path. It byte-compares every sample and re-checks every index field, the
skipped set, the aggregate SHA-256 and the manifest `sample_count` /
`total_size_bytes`. It also rejects duplicates and degenerate samples.

## Novelty and breadth notes

- No ICOS Carbon Portal object and no raw high-rate gas-analyser scalar exists
  in the local registry, accepted recipes or the downstream corpus
  (`novelty.py`). The nearest same-domain family is
  `tern_ozflux_l3_eddy_covariance_fluxes_f64`: 30-minute aggregated L3 fluxes,
  at 64 bits.
- Breadth risk: an early `zlsim gate` on 9 probe members gave `OK`, not
  redundant, with the nearest feature distance at 0.051. However, several
  smooth decimal-tick f32 families compress the probe almost as well as its
  own compressor does: `fingrid_nordic_grid_frequency_10hz_f32` (loss 0.001,
  distance 0.063), RWTH battery voltage (loss 0.001, distance 0.071) and
  downstream `power_voltage`. The probe clears the redundancy threshold
  (distance ≤ 0.05) only on the feature distance, by a modest margin. The
  final verdict comes from the post-build gate.
- Post-build `zlsim gate` on all 564 members: verdict `OK`, not redundant,
  own ratio 3.357. The nearest feature neighbour (distance 0.049) is
  `openneuro_ds004212_things_meg_ctf_i32` at a compression loss of 0.434, so
  it is not compression-equivalent. The compression-equivalent families sit
  beyond the 0.05 distance threshold: `fingrid_nordic_grid_frequency_10hz_f32`
  (loss 0.0006, distance 0.068), downstream `power_voltage` (0.0021, 0.077),
  RWTH battery voltage (0.0, 0.079) and NIST EBSD dot product (0.0019, 0.085).
  Under the gate rule (loss ≤ 0.03 AND distance ≤ 0.05) the margin is
  0.018 in distance to fingrid.
