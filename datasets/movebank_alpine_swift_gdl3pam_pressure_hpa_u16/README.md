# movebank_alpine_swift_gdl3pam_pressure_hpa_u16

Ambient barometric pressure recorded by Swiss Ornithological Institute **GDL3pam** multisensor
loggers (~1.3 g, pressure + acceleration + light) carried by free-living **Alpine swifts
(*Apus melba*)** through a full annual cycle, 2014-2017. The pressure series spans the breeding
colony, the trans-Saharan migration and the months of near-continuous flight in the
non-breeding season.

Source: nine CC0 Movebank Data Repository packages, one per colony, published 2020-11-26 by
Meier, Liechti et al. (supplement to Meier et al. 2020, *J Avian Biol* 51:e02515):

| site | handle | DOI | barometer CSV bytes | GDL3pam / reference rows |
|---|---|---|---:|---:|
| sofia (Bulgaria) | 10255/move.1154 | 10.5441/001/1.7kd62k00 | 104,764,743 | 27 / 27 |
| pirasali (Turkey) | 10255/move.1160 | 10.5441/001/1.34k562m5 | 167,030,922 | 32 / 61 |
| tarragona (Spain) | 10255/move.1166 | 10.5441/001/1.96t76sg0 | 63,433,469 | 16 / 17 |
| baden (CH) | 10255/move.1172 | 10.5441/001/1.d6n476k0 | 95,865,341 | 27 / 51 |
| lenzburg (CH) | 10255/move.1178 | 10.5441/001/1.31v444sc | 75,166,384 | 23 / 35 |
| luzern (CH) | 10255/move.1184 | 10.5441/001/1.21nq5932 | 47,989,423 | 8 / 8 |
| biel (CH) | 10255/move.1190 | 10.5441/001/1.k4g9f2n2 | 51,614,638 | 7 / 7 |
| solothurn (CH) | 10255/move.1196 | 10.5441/001/1.nn518dc4 | 65,257,911 | 9 / 9 |
| lausanne (CH) | 10255/move.1202 | 10.5441/001/1.ff3138d1 | 13,664,113 | 2 / 2 |

License: DSpace `dc.rights` = "CC0 1.0 Universal", `dc.rights.uri` =
http://creativecommons.org/publicdomain/zero/1.0/ on all nine items. Each README.txt says: "This
data file is licensed by the Creative Commons Zero (CC0 1.0) license." The README also asks for
academic citation, which is a norm and not a license condition. Both are checked on every download
and build.

## Material

- One series, `gdl3pam_barometric_pressure_hpa_u16`. Each sample is one tag deployment (a
  reference-data `deployment-id`; tag-ids are never reused). It holds the complete
  `bar:barometric-pressure` record in timestamp order as the published integer hPa
  (`954.0` -> 954), little-endian uint16. The README attribute dictionary gives the unit as
  "mbar (hPa)".
- One logger model only: reference rows with `tag-model` != `GDL3pam` (GDL1, GDL2, GDL2v2 light
  geolocators of earlier generations) are excluded. Any deployment with a non-integral value
  (a 0.1 hPa logger) is excluded rather than rescaled.
- Sampling is 30 min (2014 deployments) or 15 min (later ones), and some deployments may change
  interval. These changes are natural: they are recorded in the index (`steps_900s`,
  `steps_1800s`, `steps_other`, `steps_over_1800s`) and never resampled or filled.
- Realized scale: 147 of the 151 GDL3pam deployments (4 have no barometer rows), 3,823,481 values
  (11,809..50,995 per deployment, median 24,289), 518..1064 hPa, 7,646,962 bytes of primary output, behind
  685 MB of verbose CSV. The Movebank API needs a login, so no leaner anonymous source exists.
  The kept values are raw sensor measurements, not an aggregate.

## Policy (build and verify agree)

- Drop rows with visible=false, empty pressure, or a timestamp outside deploy-on..deploy-off (all
  counted). Drop integral values outside 450..1100 hPa and count them, never clamp. The source
  documents no sentinel, but the loggers write runs of "-2.0" during sensor failures (327 rows in
  5 deployments; 343 dropped rows in total), with isolated 2..321 hPa transients next to them. 450 hPa is about 6.3 km; the
  realized flight values run continuously down to about 510 hPa. If more than 5% of a deployment is dropped this way, exclude it as a malfunctioning
  logger.
- Duplicate timestamps keep the lowest event-id. Same-value and conflicting duplicates are
  counted, and more than 1% conflicting excludes the deployment.
- Deployments with fewer than 1,000 values or fewer than 10 distinct values are excluded and
  logged, never padded. GDL3pam deployments without barometer rows are logged.
- A (tag, individual) pair missing from reference data, a repeated event-id, or more than 1%
  malformed rows in a file is fatal.

## Scripts

- `download.sh` fetches, per site, the item and bundle JSON, README and reference data (pinned
  size, MD5 and SHA-256), runs `check-meta`, then fetches the barometer CSV. The CSV download is
  resumable (`curl -C -`, stall-bounded, no `--max-time`) and pinned by size and published MD5,
  followed by a semantic header/row check (`check-csv`). Light-level, twilight and track files are
  not fetched.
- `build.sh` runs a synthetic self-test, re-checks metadata, then parses with `csv.reader` and
  writes the samples, `index/<id>/samples.jsonl` and `filtered/<id>/ingest_stats.json`.
- `verify.sh` re-parses every CSV independently: a byte split tokenizer, its own quoted reference
  parser, its own civil-date timestamp parser and its own decimal parser. It re-derives every
  kept and excluded deployment, every sample byte and every index field, then checks range,
  degeneracy, floors and the manifest totals.

All pins live in `scripts/swift_pressure.py` (`SITES`). `python3 scripts/swift_pressure.py plan`
prints them.
