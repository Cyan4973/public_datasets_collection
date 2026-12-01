# BRO geotechnical CPT: cone resistance qc and sleeve friction fs profiles (float32)

Electric-cone penetration tests (CPTs) from the Dutch Key Register of the
Subsurface (Basisregistratie Ondergrond, BRO). Each sounding pushes a cone into
the ground at 2 cm/s and logs, among other channels, the cone tip resistance qc
and the sleeve friction fs (both MPa) at every penetration step, usually every
2 cm. One natural record is one sounding (one BRO object `CPT…`). This recipe
emits one float32 sample per sounding per quantity.

## Scope (pinned)

- Register: BRO CPT, public API `https://publiek.broservices.nl/sr/cpt/v1/`
  (OpenAPI at `openapi.json`), anonymous.
- Population: `qualityRegime = IMBRO`, `cptStandard = ISO22476D1` (modern
  electric cones), object registration time 2024-01-01 to 2024-06-30, whole
  Netherlands bounding box. That is 7,351 soundings, of which 3,124 are
  registered, not under review, and penetrated at least 20.0 m
  (`finalDepth - predrilledDepth`).
- The 20 m cut keeps the median profile above the 1,000-value floor. The
  population median penetration is 17.7 m, which is about 880 rows at 2 cm;
  the selected soundings have a median of 26.3 m. It is a declared cut on a
  catalogue field, applied before download, not a filter on decoded output.
- NEN5140/NEN3680 soundings (older standards, coarser 0.1 MPa qc lattice) and
  IMBRO/A records are excluded by the search criteria.
- `sources.tsv` pins the 3,124 broIds; `discover.sh` documents how they were
  obtained (12 half-month searches, each under the 2,000-result server cap).

## Series

| series | content |
|---|---|
| `cpt_cone_resistance_qc_res0001mpa_f32` | qc profiles from soundings reported at 0.001 MPa resolution |
| `cpt_cone_resistance_qc_res001mpa_f32` | qc profiles from soundings reported at 0.01 MPa resolution (about a third of contractors) |
| `cpt_local_friction_fs_res0001mpa_f32` | fs profiles (0.001 MPa resolution), only for soundings that measured fs |

qc and fs are never interleaved. qc is split by reporting lattice because the
contractors' tick size differs by 10×. The classification is per sounding:
`0.1` if at least 50% of values are multiples of 0.1 MPa, else `0.01` if at
least 50% are multiples of 0.01 MPa, else `0.001`. Soundings classified at
0.1 MPa, and fs columns not at 0.001 MPa, are excluded and counted in
`build_stats.json`.

## Decoding

The object XML (`dispatchDataResponse`, dscpt 1.1 / cptcommon 1.1) carries
the measurements in `cptcommon:conePenetrationTest/cptcommon:cptResult/
cptcommon:values` as swe TextEncoding text (`decimalSeparator="."`,
`tokenSeparator=","`, `blockSeparator=";"`). Each row has 25 fields in the
order of the cptcommon 1.1 `ParametersType` sequence
(`https://schema.broservices.nl/xsd/cptcommon/1.1/cptcommon.xsd`):

```
0 penetrationLength  1 depth  2 elapsedTime  3 coneResistance
4 correctedConeResistance  5 netConeResistance  6-9 magneticFieldStrength X/Y/Z/Total
10 electricalConductivity  11-15 inclination EW/NS/X/Y/Resultant
16 magneticInclination  17 magneticDeclination  18 localFriction  19 poreRatio
20 temperature  21-23 porePressure U1/U2/U3  24 frictionRatio
```

Each object's own `cptcommon:parameters` element lists the same 25 names in
the same order with `ja`/`nee` flags; build and verify both require this. The
column identity was cross-checked on probe soundings: frictionRatio (24)
matches 100·fs/qc. The screener's "col 21" in CPT000000225764 is porePressureU1;
that sounding has no fs (`localFriction = nee`).

Double registrations: 9 broIds in the pinned list carry token-identical qc
and fs columns to an earlier broId (the same measurement delivered twice, e.g.
CPT000000235429 / CPT000000235553). Build and verify both keep the first
broId in sorted order and drop the later copy from every series; the mapping is
in `build_stats.json` (`duplicate_of`). That leaves 3,115 distinct soundings.

Missing values: `-999999` is dropped per column. A missing qc never removes an
fs value, and the reverse also holds. The dissipation-test value blocks are
ignored.

## Scripts

- `discover.sh`: metadata-only searches, regenerates `sources.tsv`. Not part
  of the normal run.
- `download.sh`: one curl GET per pinned broId, polite pacing (0.2 s),
  retries, resumable. Every response must be HTTP 200 XML with the right
  broId, `CPT_O`, IMBRO, ISO22476D1 and a complete document. All files are
  then fully parsed, and size and SHA-256 are recorded in
  `downloads/<id>/download_manifest.tsv`. Expected volume is about 1.0 GB.
- `build.sh`: `scripts/bro_cpt.py build` (xml.etree + decimal), writes samples,
  `index/<id>/samples.jsonl` and `filtered/<id>/build_stats.json`.
- `verify.sh`: `scripts/verify_cpt.py`, an independent string-level parser
  that re-derives every sample. It compares bytes, index fields, sha256 and
  min/max, rejects stray files and degenerate samples, and checks manifest
  counts and the floors.

## Realized output

| series | samples | values | bytes | median values |
|---|---|---|---|---|
| qc 0.001 MPa | 2,167 | 3,576,732 | 14,306,928 | 1,500 |
| qc 0.01 MPa | 938 | 1,552,433 | 6,209,732 | 1,472 |
| fs 0.001 MPa | 3,092 | 5,096,080 | 20,384,320 | 1,495 |

Total 6,197 samples, 40,900,980 bytes (shortest 822 values, longest 4,089).
Exclusions: 10 soundings with qc on a 0.1 MPa lattice, 13 without fs, 10 with
fs on a 0.1 MPa lattice, 9 double registrations. The 3,124 object XMLs
total 933,340,247 bytes.

A few hundred values in each series are slightly negative (qc down to
-1.0 MPa, fs down to -0.1 MPa). These are zero-offset drift in very soft
layers, kept as delivered.

## License

CC0 1.0. The data.overheid.nl CKAN record 82536 "BRO - Geotechnisch
sondeeronderzoek (CPT) as-is" (publisher TNO) has
`license_id = http://creativecommons.org/publicdomain/zero/1.0/deed.nl`. The
parent BRO record is marked Public Domain.

## Caveats

- Object responses include a `dispatchTime`, so their hashes cannot be pinned
  before download; validation is semantic, and hashes are recorded after
  download.
- The XML is mostly sentinel padding. Roughly 1 GB of download yields about
  36 MB of float32 output. The only bulk alternative is the full-register
  6.85 GB GPKG zip, so the per-object API is the leaner route for a bounded
  subset.
- Step size varies by contractor (mostly 2 cm, some 1 cm). This is natural
  variation within one standard and is not split.
