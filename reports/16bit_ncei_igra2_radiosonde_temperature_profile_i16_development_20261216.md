# IGRA2 radiosonde temperature profile int16 development

## Outcome

Accepted `ncei_igra2_radiosonde_temperature_profile_i16` from the NOAA NCEI
Integrated Global Radiosonde Archive, version 2.2 (IGRA2), period-of-record
(`data-por`) station files.

This is the first upper-air temperature family and the first IGRA family in the corpus. The
radiosonde modality already exists through `meteofrance_rs_hr_ascent_pressure_pa_i32`,
which has a different source (Météo-France open data), quantity (pressure in Pa) and width (32-bit).
The novelty is therefore a new source, not a new modality.

## Source and rights

- Source: `https://www.ncei.noaa.gov/data/integrated-global-radiosonde-archive/access/data-por/<STATION>-data.txt.zip`
  (one fixed-width ASCII member `<STATION>-data.txt` per zip).
- Format: `igra2-data-format.txt`. TEMP is in cols 23-27 as integer tenths of °C; -9999 means
  missing and -8888 means removed by IGRA QA.
- Stations fetched: 35, totalling 1,667,055,362 bytes. Sizes are pinned in `stations.tsv` from the 2026-12-12
  listing. Each zip must pass a full member CRC check, the member name check and header/level-record checks.
- License: U.S. Government work (NOAA NCEI). The ISO metadata for collection C00975 gives
  `otherRestrictions` with only a citation request (Durre et al. 2016,
  DOI 10.7289/V5X63K0Q), a distribution-liability disclaimer and a use-liability
  disclaimer, and no use or redistribution restriction. This is the same basis as the accepted
  `noaa_ghcn_daily_*` and `noaa_isd_lite` recipes.

## Shape and conversion

Each natural record is one IGRA2 station period-of-record file, the source's own distribution
unit. A sample holds that station's soundings in file order, with every level that has a valid TEMP
in reported ascent order. This mirrors the accepted Argo per-float profile-history and
SIMBA per-deployment precedents.

- Soundings whose header YEAR is after 2025 are skipped, so the daily regeneration of the zips does not
  change the output.
- -9999 and -8888 are dropped. Every other value is kept whatever its TFLAG (blank/A/B). Unknown flags,
  short records, NUMLEV mismatches and values outside int16 are fatal.
- Values are stored unchanged as little-endian int16. PRESS, GPH, RH, DPDP and wind are not emitted.
- The auxiliary `igra2_sounding_temperature_count_u16` holds the number of kept temperatures per sounding
  and preserves sounding boundaries. It does not count toward acceptance.

## Accepted output

- Stations: 35 (8 tropical, 6 subtropical/arid, 13 mid-latitude, 8 polar/Antarctic)
- Primary samples: 35
- Primary values: 65,773,084
- Primary bytes: 131,546,168
- Minimum sample: 766,881 values (McMurdo)
- Median sample: 1,553,153 values (Perth)
- Maximum sample: 3,562,010 values (Lindenberg)
- Soundings with temperature: 1,676,666
- Value range: -999..516 tenths °C; distinct values per station 975..1,316
- Auxiliary bytes: 3,353,332
- Strict v2: OK. Nearest `tr_train:chbmit_fz_cz_1d_var` at fdist 0.387 (d_bf 0.23), best_bf
  2.374 (`zl.delta_int`), gap_pct -0.67, mode share 0.8%.

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh`, run by the judge: exit 0. Every station was re-derived byte for byte by a separate
  chunked decoder, and the pins, index, manifest totals and degeneracy floors matched.
- `build.sh` reads only `.data/downloads/<id>/`, and no script contains credentials or network calls
  outside `download.sh`.
- Bytes (stdlib `array`, four stations in full):
  - Lapse-rate profiles look physically sensible.
  - The 2.9% spike at exactly 0 at Thiruvananthapuram is the reported 0 °C freezing level:
    LVLTYP 20 significant levels at 540-580 hPa.
  - The two -999 values sit inside continuous cold-tropopause profiles (-963, -999, -963 at about 90-103 hPa),
    so they are not sentinels.
  - Repeated identical soundings: 546 of 1,676,666 (0.03%). There are no date-order violations.
- Lattice:
  - US and US-operated stations carry full 0.1 °C resolution.
  - GTS TEMP-coded stations follow the WMO sign-parity tenths rule from about 1970.
  - Some 1940s-50s decades are whole-degree.
  - These are observing-practice changes inside each station record at the same unit and scale, not a
    scale mix between samples.
- Rights: the judge fetched the C00975 ISO XML. It contains only a citation request and liability disclaimers.
- Novelty:
  - `novelty.py --terms` found no IGRA or upper-air temperature family locally or downstream.
  - `--url` crashes on an unrelated malformed exomol URL. With that URL skipped, the IGRA paths match only
    this recipe.
  - `--type/--instrument/--archive` return 0 matches.
  - The card's `new_modality` claim was downgraded to `new_source` because the Météo-France radiosonde pressure i32
    family exists.
