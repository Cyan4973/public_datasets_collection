# adsb.lol ADS-B barometric altitude int32 development

## Outcome

Accepted `adsblol_globe_history_2026_adsb_baro_altitude_ft_i32` from the adsb.lol `globe_history_2026` daily release `v2026.12.21-planes-readsb-prod-0`.

It is distinct from the accepted `adsblol_globe_history_adsb_vertical_rate_i16`:

| | Vertical-rate recipe (accepted) | This recipe |
|---|---|---|
| Repository | `globe_history_2025` | `globe_history_2026` |
| Release | `v2025.12.30` | `v2026.12.21` |
| Field | 7, vertical rate (ft/min) | 3, barometric altitude (ft) |
| Width | int16 | int32 |

The two recipes share no file. Vertical rate is a 64 ft/min-step rate that sits mostly at zero. Altitude is a level signal on a 25 ft step, with cruise plateaus at flight levels and climb and descent ramps. Strict v2 rates it STRONG: the nearest family is `nd:appl_pressmmhg` at fdist 0.457, and the production gap is -27.2%.

## Source and rights

**Source**
- Repository: `https://github.com/adsblol/globe_history_2026`.
- Release `v2026.12.21-planes-readsb-prod-0`, published 2026-12-22T03:30:47Z, written by readsb 3.16.15 05df27d.
- Part `.tar.aa`: 2,000,000,000 B, ETag `"0x8DF5FDC37F993D4"`.
- Downloaded: the leading prefix, bytes 0-1,249,999,999, with SHA-256 `65bd39bd59a3c599acf19f6e24756912da6e7132674ee4bedeefea056ee64120` pinned in `download.sh`.
- GitHub publishes a digest only for the whole part, so the prefix pin comes from the first full fetch.

**License: ODbL 1.0**
- The GitHub repository license field is `ODbL-1.0`.
- The repository README and the in-tar `README.txt` for this exact day and tag say: "This database is made available under the Open Database License".
- Feeder contributions are waived under CC0. `LICENSE-ODbL.txt` and `LICENSE-cc0.txt` are both in the tar, and `download.sh` checks them.
- ODbL requires attribution and share-alike. The manifest keeps the notice.

**Privacy**
- No identifiers are emitted: no ICAO address, registration, callsign, position or timestamp.
- Samples are named by tar member ordinal.

## Shape and conversion

**Natural record.** One record is one `traces/<xx>/trace_full_<icao>.json` member, i.e. one aircraft over one UTC day. The tar walk:
- checks every header checksum and every gzip CRC
- handles GNU long-name and pax headers
- stops at the member cut by the prefix boundary, at byte 1,249,997,312

**Values.** For each trace, the rows used are those with `trace[i][9] == 'adsb_icao'`. Their integer `trace[i][3]` (alt_baro) is packed unchanged as little-endian int32, in source row order. Rows whose altitude is `'ground'` or null are skipped and counted.

**Whole-trace rejection.** A trace is dropped whole if any of these holds:
- a kept row has the geometric-altitude flag (`flags & 8`)
- a value is off the 25 ft lattice, non-integer, or outside int32
- time goes backwards
- the file is for the wrong day
- fewer than 1,000 values remain
- all remaining values are equal

Values are never removed from inside a kept trace. Every rejected ordinal is listed with its reason in `skipped_traces.jsonl`.

**Why int32.** readsb publishes signed integer feet, and the ADS-B altitude field spans -1,000..50,175 ft. In the realized output, 23.3% of values are above 32,767 and 0.55% are negative, so neither int16 nor uint16 can hold the series.

## Accepted output

**Input**
- Prefix bytes: 1,250,000,000.
- Complete tar members: 29,472, of which 29,342 are `trace_full`, all from readsb 3.16.15. They span 122 trace buckets.

**Trace outcomes**
- Kept: 12,526.
- Rejected, 16,816 in total: 16,623 short, 181 geometric-altitude flag, 11 off the 25 ft lattice, 1 constant.

**Rows skipped inside kept traces:** 4,251,363 `ground` and 2,941 null.

**Size**
- Primary samples: 12,526.
- Primary values: 31,845,410.
- Primary bytes: 127,381,640.
- Sample size: minimum 1,000 values, median 2,242, maximum 18,518.

**Values**
- Range: -525..126,200 ft. 47 values in 23 traces are above 50,175 ft; they are isolated source spikes and are disclosed in the README.
- Distinct values: 1,986.
- Top value: 37,000 ft, at 2.54% of values.
- 41.2% of values are multiples of 100. 616 traces hold only multiples of 100 (Gillham lattice) and are flagged `all_multiples_of_100ft` in the index.

**Aggregate SHA-256:** `d2646629f84de7afdf4ae4249123714412534bf0966377f6ad7ff1b68dbf9457`

## Judge checks

**Gate.** `python3 tools/autocollect/gate.py staging/adsblol_globe_history_2026_adsb_baro_altitude_ft_i32` passed. Its one hollow-width warning (subsample range -425..59,200) is answered by a full census:
- 7.40M values are above 32,767, so int16 cannot hold the series.
- 176,543 values are negative, so uint16 cannot hold it either.
- The upper 16 bits are 0x0000 for 99.44% of values, 0xFFFF for 0.55% (sign extension) and 0x0001 for 32 values. That matches the accepted Pilatus i32 pattern, not the rejected widened-16-bit-code cases (WMAP, NAMSS).

**Verify.** I ran `bash staging/<id>/verify.sh` myself: rc=0, `failures=[]`. It re-derived all samples with the stdlib `tarfile` module and they were byte-identical. The skipped list matched exactly, and `build.sh` reads only local files.

**Bytes.** I unpacked all 12,526 samples with `struct`:
- 100% of values are on the 25 ft lattice.
- 39.0% of deltas are zero, and the other common deltas are ±25, ±75 and ±50.
- There are no duplicate sample hashes.
- Spot traces show taxi, climb, cruise-plateau and descent profiles.
- I looked at 12 of the 47 high values. Each is a 1–3 point glitch inside a smooth profile, for example 35000, 70300, 35000.

**Field check.** I decoded ordinal 1 directly from the tar. My own extraction of `trace[i][3]` matched the sample bytes exactly, and `geom_alt` (field 10) differs from field 3 in 3,618 of 3,658 rows, which confirms the barometric field.

**Rights.** The GitHub API returned license `ODbL-1.0` and a public repository. The in-tar README and the licence texts were read from the downloaded prefix.

**Novelty**
- `novelty.py` crashed while parsing an unrelated recipe's URL, so I ran it through a `/tmp` wrapper. It found no downstream or registry altitude family.
- The `--type`, `--instrument` and `--archive` queries each returned 0 matches.
- `opensky_states` holds a float32 snapshot of geometric altitude in metres. The downstream `tabular_elevation_f32` is a 1.1 MB cross-recipe float32 aggregate.
- I labelled the novelty `new_quantity`.

**Strict v2.** STRONG, with no redundant series, sibling clones, fill warnings or interleave warnings.
