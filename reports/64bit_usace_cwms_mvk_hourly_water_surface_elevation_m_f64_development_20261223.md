# USACE CWMS MVK hourly water-surface elevation float64 development

## Outcome

Accepted `usace_cwms_mvk_hourly_water_surface_elevation_m_f64`, hourly
instantaneous water-surface elevation from the U.S. Army Corps of Engineers
Corps Water Management System (CWMS) Data API, Vicksburg District (MVK),
version `DCP-rev`. Each value is the double CWMS stores and serves in SI with
`unit=SI`.

This is a new source in a known modality. The 64-bit corpus already holds
USGS daily gage height (`usgs_nwis_gage_height_daily`) and NOAA coastal water
level (`noaa_coops_water_level`, `noaa_tides_water_level`,
`noaa_stofs2d_glo_adcirc_station_water_level_f64`). None of them uses CWMS,
and Strict v2 places none of them among the 10 nearest neighbours.

The recipe passed one repair cycle. The first build started at 2017-01-01
and still carried district datum-processing artifacts:
- Sardis and Grenada Lake-Tailwater held the datum twice for 4,914 rows each.
- 11 sites carried an 18-hour stage-without-datum event on 2017-03-16/17.
- 23 sites carried a double-converted 2017-01-01T00Z row.

The build now starts 2017-08-01T00Z, which removes all three classes without
editing any value.

## Source and rights

- API: `https://cwms-data.usace.army.mil/cwms-data/timeseries`, public and
  anonymous, `Accept: application/json;version=2`
- Series: `<Location>.Elev.Inst.1Hour.0.DCP-rev`, office MVK, unit=SI,
  page-size=100000 (one complete page per location; `total == len(values)`,
  no `next-page`)
- Download window: 2016-01-01T00Z..2025-12-31T23:59:59Z; 140 responses,
  368,727,070 bytes of JSON (per-response SHA-256 in `download_inventory.json`)
- Location list: `locations.tsv`, pinned 2026-12-23. It holds 140 of the 169
  MVK DCP-rev Elev catalog entries: extent covers 2016-2026, no
  piezometer/seepage/well sites.
- License: U.S. Government work, public domain under 17 U.S.C. 105. The data
  come from MVK's own GOES DCP gauges, revised by the district.
  `download.sh` fetches the statute page and fails without the sentence.
  Partner-supplied CWMS versions are not used.

## Shape and conversion

Each natural record is one gauge location's hourly series. The build drops
rows before 2017-08-01T00Z. That leaves 73,800 slots at most per sample.

Missing-value policy: drop null, non-finite, and quality MISSING (0x4) or
REJECTED (0x10) values. Gaps are not filled.

Conversion: the JSON number is parsed to the identical binary64 and packed
with `struct '<d'`. There is no rounding, rescaling or datum offset.

A location is accepted only if all of these hold:
- at least 36,900 kept values;
- every value within -50..1000 m;
- at least 97% of values on the 0.003048 m lattice;
- at least 50 distinct values;
- a mode share of at most 50%.

Rejected locations:
- 17 off_lattice: another stored representation, such as datum-shifted
  lattices, or 82-96.9% shares;
- 6 out_of_range: stored spikes down to -3032 m.

Accepted sites keep in-range as-stored gauge glitches. The README lists them.

## Accepted output

- Pinned locations: 140; accepted 117, off_lattice 17, out_of_range 6
- Primary samples: 117 (`water_surface_elevation_m_f64`, one per gauge)
- Primary values: 8,490,292
- Primary bytes: 67,922,336
- Minimum sample: 55,460 values
- Median sample: 72,995 values
- Maximum sample: 73,794 values
- Lattice share per accepted site: 97.25% (Darling) to 99.997%
- Maximum mode share per site: 9.3% (Wallace Lake-Tailwater)
- Strict v2: OK
  - nearest neighbours: `appliances_energy_uci:appl_t2` (fdist 0.174), then
    `appl_t8` (fdist 0.228)
  - best_bf 14.73 (`zl.delta_int`), production gap -2.93%, mode share 1.6%
  - no clones, sibling clones, fill warnings or interleave warnings

## Judge checks

- `gate.py staging/<id>`: PASS, no warnings.
- `verify.sh` (my run): verify ok, 117/17/6 decisions, `expected_samples.tsv`
  pins checked. `verify.py` independently rebuilds every sample byte for byte
  (Decimal parse, bitwise quality decode, exact-rational lattice test).
- `build.sh` reads only stored responses under `.data/downloads/`.
- Repair confirmed on the bytes:
  - no Jan-1 00Z double-conversion rows after 2017-08 (the two Jan-1 hits are
    real low New Orleans stages);
  - one isolated value at about 0.3048x its neighbours (a Deer Park spike);
  - Sardis and Grenada Lake-Tailwater stay in normal ranges.
- Value distributions: per-site ranges are physically plausible; zlib
  compresses the samples 2.2x (free rivers) to 18.6x (regulated pools).
- Mantissas: a mix of 6-decimal-roundable and unrounded product forms. About
  13% of the values in a 12-site check match no simple product form, so the
  bytes are upstream-stored doubles, not locally widened integer centifeet.
- No near-duplicates: no gauge pair shares more than 3.1% identical
  (timestamp, value) pairs.
- README glitch counts match the bytes:
  - Ha Ha Bayou: 56 zero readings;
  - Warren: 56 values at 425.73 m;
  - Leland: 4 high spikes; Macon Lake: 4;
  - Ross Barnett-Tailwater: 36 readings near 0 m;
  - Star City: 2 negative readings;
  - Connerly Dam: 83 h at 30.48 m;
  - Asc Tippo Str-LS: a 604 h tail at 30.479999999999997 m;
  - Bodcau Lake-Tailwater: the longest flat run, 3,987 h;
  - Darling: a +45 ft offset step lasting about 110 h in September 2017.
- Not listed in the README but consistent with its keep-as-stored policy:
  single-hour spikes that return immediately at about ten more sites (e.g. Ft
  Necessity to 24.2 m, Boughton +7 m), and a bimodal sensor flip at Dermott in
  December 2024. All are in range and well under 0.1% of each sample.
- Rights: I read the stored 17 U.S.C. 105 page. No credential patterns appear
  in any script.
- Novelty:
  - `novelty.py --terms` finds no other CWMS recipe, registry row or
    downstream entry. `--url` crashes on a bracketed URL in another recipe
    (known tool bug), so I grepped `datasets/`, `staging/` and
    `attempts/dataset_status.tsv` directly instead.
  - `--archive usace_cwms_data_api` and `--instrument` each return 0
    families.
