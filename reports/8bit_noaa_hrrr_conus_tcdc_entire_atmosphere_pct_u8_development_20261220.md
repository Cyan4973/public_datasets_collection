# NOAA HRRR CONUS total cloud cover (entire atmosphere) uint8 development

## Outcome

Accepted `noaa_hrrr_conus_tcdc_entire_atmosphere_pct_u8`: 92 complete HRRR v4 CONUS total-cloud-cover analysis fields, decoded from GRIB2 to the native integer percent codes NOAA stores.

It is the first 8-bit numerical-weather-prediction model-state field in the corpus. The only other recipe from this bucket is the accepted 16-bit `noaa_hrrr_conus_sfc_cape_grib_codes_u16`, and the two differ in every respect that matters:

- **Quantity:** surface CAPE (10 J/kg lattice, unbounded) vs total cloud cover (bounded 0..100 %).
- **Files:** t21z vs t18z wrfsfcf00, so no byte range is shared.
- **Dates:** summer 2024 daily vs every 4th day of 2024.
- **Width:** u16 vs u8.

The CAPE recipe left out sibling fields to keep itself homogeneous. It did not reserve the source.

## Source and rights

- **Source:** NOAA NODD bucket `s3://noaa-hrrr-bdp-pds` (us-east-1), read over anonymous HTTPS. The bucket is not requester-pays.
- **Files:** `hrrr.<yyyymmdd>/conus/hrrr.t18z.wrfsfcf00.grib2` and its wgrib2-style `.idx` sidecar.
- **Selection:** one message per file, `TCDC:entire atmosphere:anl`, matched by exact `.idx` string. It is message 116 of 170 in all 92 files.
- **Fetch:** each message is range-fetched with an HTTP range GET. Offset, length and sha256 are pinned for all 92 in `scripts/plan.tsv`.
- **License:** the AWS Open Data Registry entry `noaa-hrrr-pds.yaml` says: "NOAA data disseminated through NODD are open to the public and can be used as desired ... NOAA requests attribution ... not permissible to state or imply endorsement." The judge re-read it on 2026-12-20; it matches the manifest and README quote word for word and covers this exact bucket.
- **Attribution:** the README has an Attribution section.

## Shape and conversion

- **Natural record:** one GRIB2 message, i.e. one complete 1799 x 1059 Lambert-conformal field (1,905,141 points) per sample.
- **Asserted layout:** every message must match the pinned layout:
  - centre 7
  - grid 3.30, scan mode 0x40
  - product 4.0, category 6 / parameter 1 (TCDC)
  - surfaces 10/255 (entire atmosphere)
  - forecast time 0
  - data template 5.3 with R=0, E=0, D=0, group splitting 1, missing-value management 0, order-2 spatial differencing with 2 extra octets
  - no bitmap (indicator 255)
- **Decoding:** complex packing and second-order spatial differencing are undone exactly. The stored integer X is the cloud cover in percent; nothing is rescaled or reordered.
- **Output:** samples are written in GRIB scan order as stored (rows south to north, columns west to east) as uint8.
- **Missing values:** there are none in the message. A field with one code at 80% or more of the grid is fatal in build and verify.

## Accepted output

- Grid days planned / present / missing: 92 / 92 / 0
- Primary samples: 92 (one series, `tcdc_entire_atmosphere_pct_u8`)
- Primary values: 175,272,972
- Primary bytes: 175,272,972
- Sample size: 1,905,141 values (min = median = max)
- Download: 83,207,117 bytes of messages (689,340 .. 1,082,945 per message) plus 828,597 bytes of `.idx` files
- Group-reference bits: 9 in every message
- Distinct codes: 101 (0..100) in every field
- Per-field clear (0): 4.3% .. 42.8%
- Per-field overcast (100): 9.9% .. 51.6%
- Largest single-code share: 51.6%
- Pooled shares: 0 = 22.71%, 100 = 24.41%, 50 = 1.22%, 97-99 = 6.71%, 1-99 = 52.88%
- Aggregate sample SHA-256, date order: `23f057c9a2ba2066f2e950f6a5bfee4a111d86cefe02d51c126538eb4e06bb95`
- Strict v2: OK. Values for this series: best_bf 2.978, top op `zl.delta_int`, gap_pct 4.43, mode share 0.368.
  - Nearest family: `tr_ood:sunshine_minutes_u8` (fdist 0.357, d_bf 0.025, c_top3 0.133).
  - Not a clone. No redundant, sibling, fill or interleave warnings.

## Judge checks

- **Gate:** `gate.py staging/<id>` printed PASS with no warnings.
- **verify.sh:** I ran it myself and it passed (61 s). It re-decodes all 92 messages with a separate section walker and bit reader and requires byte equality, index fields, manifest totals, the 0..100 domain, top-code share under 80% and no duplicates.
- **Independent decode:** in `/tmp`, I wrote my own struct-based GRIB2 header reader and template-5.3 decoder, without reference to the recipe code.
  - Headers of 4 messages confirmed: discipline 0, centre 7, 18Z reference, grid 3.30 1799x1059 scan 0x40, product 4.0, parameter 6/1, surface 10, forecast time 0, DRS 5.3, R=0.0, E=0, D=0, bitmap 255.
  - Decoded values matched the built samples byte for byte for 20240101, 20240516, 20240909 and 20241226.
- **Spatial structure:**
  - Mean |diff| is about 3-4 at lag 1 and lag 1799. Lag 1799 is lower than 1798 and 1800, which confirms the row length.
  - It is 32-63 at lags 1000 and 950000, as expected for uncorrelated points.
  - Row means differ south to north and value runs are cloud-like, so the field is real and correctly decoded.
- **Near-duplicates:** consecutive and distant date pairs agree on only 10-25% of pixels, with mean |diff| of 29-48. No near-duplicates.
- **Provenance:**
  - `plan.tsv` (all 92 sha256 pinned) equals the download's `messages.tsv`.
  - Message lengths sum to 83,207,117, as the manifest says.
  - The TCDC line is message 116 in all 92 `.idx` files.
- **Hygiene:**
  - build.sh, verify.sh and the scripts make no network calls.
  - The scripts contain no credentials.
  - `__pycache__` is gitignored globally.
- **Novelty:**
  - `novelty.py` gave a same-host-only match (the CAPE recipe) and no same-path match. The tool crashes on a malformed URL in another recipe, so I ran it through a wrapper that skips bad URLs.
  - Cloud-cover terms match only DWD station oktas (a u8 time series of a different shape) and Landsat scene metadata (f64). Nothing matches downstream.
  - `--type sim_atmos_field` has no 8-bit member.
- **Rights:** I fetched the registry YAML myself and confirmed the License text and the bucket ARN.
- **Minor nit, not blocking:** the manifest gives the `.idx` resource `size_bytes` as 830,805. That is `du -sb` including the 2,208-byte btrfs directory entry; the actual file total is 828,597. This is documentation on an auxiliary resource only.
