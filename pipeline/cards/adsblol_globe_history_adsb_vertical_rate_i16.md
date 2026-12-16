# adsb.lol Global ADS-B Flight History (readsb globe_history, ODbL), 2025-12-30 prod release: Per-Aircraft-Day Trace Vertical Rate (ft/min, native ADS-B 64 ft/min lattice) from Direct ADS-B Positions, Int16

- Candidate id: `adsblol_globe_history_adsb_vertical_rate_i16`
- Width: int16
- Quantity: Aircraft vertical rate in feet per minute (barometric rate when available, else geometric; both transmitted on the ADS-B 64 ft/min lattice), one value per trace point, in time order for one aircraft over one UTC day; rows restricted to source type 'adsb_icao' with non-null rate
- Source: https://github.com/adsblol/globe_history_2025
- Resources: https://github.com/adsblol/globe_history_2025/releases/download/v2025.12.30-planes-readsb-prod-0/v2025.12.30-planes-readsb-prod-0.tar.aa, https://github.com/adsblol/globe_history_2025/releases/tag/v2025.12.30-planes-readsb-prod-0, https://github.com/wiedehopf/readsb/blob/dev/README-json.md#trace-jsons
- License: ODbL-1.0 (database); feeder contributions waived to CC0-1.0
- License evidence: https://raw.githubusercontent.com/adsblol/globe_history_2025/main/README.md
- License quote: This database is made available under the Open Database License: http://opendatacommons.org/licenses/odbl/1.0/. (the in-tar README.txt of the pinned release repeats this, attaches LICENSE-ODbL.txt, and adds: 'By feeding adsb.lol, you agree ... to waive all copyright and related or neighboring rights to your data, associating your work with the CC0 license.')
- Natural record: One aircraft-day trace file traces/<xx>/trace_full_<icao>.json (gzip JSON written by readsb), the full day's position/state history of one aircraft; sample = that trace's vertical-rate values in time order. Keep traces with >=1000 qualifying values (probe: median trace has 759, 42% exceed 1000)
- Estimated samples: 8,000
- Estimated primary values: 21,000,000
- Estimated download bytes: 800,000,000
- Estimated primary bytes: 42,000,000
- Decode path: curl one byte range of part .aa that starts at the pinned tar offset 763256320 (the './traces/' directory header follows 48 heatmap files of ~1 GB in total and the acas/ files; download.sh should check that the 512-byte header there reads './traces/'). Walk the ustar headers with struct (name 0:100, octal size 124:136, 512-byte padding) and keep only members wholly inside the range. Decompress each with gzip, parse with json, read trace rows r[7] (vertical rate) where r[9]=='adsb_icao' and r[7] is not None, and pack as '<h'. All stdlib.
- Novelty kind: new_modality
- Measurement type: aircraft_vertical_rate
- Instrument line: ADS-B 1090ES airborne velocity (DF17 TC19) via readsb feeder network
- Archive collection: github.com/adsblol/globe_history_2025 releases
- Novelty evidence: novelty.py --url github.com/adsblol/globe_history_2025 --terms readsb vertical_rate adsb.lol: no URL, recipe, registry, ledger or downstream matches; grep of registry/ledger for adsb/ads-b/opensky/readsb finds nothing; --type aircraft_vertical_rate --archive github.com/adsblol: 0/0. No aircraft surveillance (ADS-B/Mode S) family exists at any width; vehicle_telemetry holds train GPS speed u8, comma steering f64 and OpenF1 speed/rpm.
- Homogeneity: One quantity (ft/min), one unit and one lattice (64 ft/min in DF17 airborne velocity messages). Restricting to 'adsb_icao' rows drops MLAT, TIS-B and ADS-R points, which carry off-lattice derived rates (24k of 560k values in the probe). One release day, one readsb version (3.16.6). Single scalar per series, with no interleaving.
- Risks: ODbL is a share-alike database licence. It is permissive for use but carries attribution and share-alike; the corpus already holds ODbL OSM material. The emitted series has no aircraft identifiers (ICAO hex and registration stay out of the payload), so personal-data exposure is negligible. Download is large relative to output (about 5% extraction), but the absolute signal is tens of MB and no leaner per-trace source exists. The builder must ignore the truncated final tar member. Rare glitch values occur (probe min -32448), which still fit i16. GitHub release assets serve via a signed CDN redirect, so use curl -L with resumable ranges.
- Probe evidence: HEAD on .tar.aa: content-length 2000000000, ranges honoured. A tar-header walk by 512-byte range GETs found heatmap/*.bin.ttf members, then LICENSE-ODbL.txt at 762891776, README.txt, acas/, LICENSE-cc0.txt, and './traces/' at 763256320, with the first member traces/1c/trace_full_89631c.json (B77W A6-ENZ, 2228 points) at 763257344. Decoding it gave rates on multiples of 64, -5312..4096, 645 zeros, zlib 3.15x. A 20 MB contiguous probe from the traces offset held 499 traces, median 759 rate values; 209 traces with >=1000 values gave 534,395 values, 17.3% zeros, top values 0, ±64, -704, -128, -768, zlib 3.31x on i16 LE. Row source types: adsb_icao 678k, adsr 16k, adsb_icao_nt 15k, mlat 5k, tisb 4k.

Proposed by the autocollect scout on 2026-12-16 (transcript `.data/pipeline/logs/scout_16bit/scout.20261216_032508_750511.jsonl`).
