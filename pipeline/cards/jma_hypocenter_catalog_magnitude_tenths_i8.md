# Japan Meteorological Agency (JMA) Unified Hypocenter Catalog (Seismological Bulletin of Japan, 'Shingen data', Government of Japan Standard Terms of Use 2.0, compatible with CC BY 4.0): per-event JMA magnitude at its native 0.1-unit resolution, stored as an exact signed integer number of tenths (Mj -3.x..9.x becomes -3x..9x). Fixed-width 96-char records, columns 53-54, decoded with the JMA negative-magnitude codes ('-1'..'-9' = -0.1..-0.9, 'A0'..'C9' = -1.0..-3.9). Only JMA magnitude types D/d/V/v (displacement and velocity Mj) are kept; blank and foreign-agency (e.g. 'B') magnitudes are dropped. Time order as stored. One yearly catalog file (hYYYY.zip) per sample, 1998-2024 (27-28 files incl. h199710), Int8

- Candidate id: `jma_hypocenter_catalog_magnitude_tenths_i8`
- Width: int8
- Quantity: Earthquake magnitude (JMA Mj, displacement or velocity), 0.1-magnitude-unit tick lattice, for every located event in and around Japan, in origin-time order
- Source: https://www.data.jma.go.jp/svd/eqev/data/bulletin/hypo.html
- Resources: https://www.data.jma.go.jp/svd/eqev/data/bulletin/data/hypo/h2016.zip, https://www.data.jma.go.jp/svd/eqev/data/bulletin/data/hypo/h2024.zip, https://www.data.jma.go.jp/svd/eqev/data/bulletin/data/hypo/h1998.zip, https://www.data.jma.go.jp/svd/eqev/data/bulletin/data/format/fmthyp_j.html
- License: Government of Japan Standard Terms of Use (Version 2.0) / Public Data License 1.0, stated compatible with CC BY 4.0 (attribution: Japan Meteorological Agency)
- License evidence: https://www.jma.go.jp/jma/en/copyright.html
- License quote: Information made available on the Japan Meteorological Agency website (hereinafter referred to as "Content") may be used in accordance with the terms and conditions of use stipulated in Public Data License (Version 1.0) ... The Terms of Use are compatible with the Creative Commons Attribution License 4.0 ... Content based on the Terms of Use may be used under the CC License in lieu of the Terms of Use.
- Natural record: One yearly hypocenter catalog file (hYYYY.zip, a single deflated text member of 96-byte event lines). The sample is the magnitude series of every JMA-magnitude event in that year, in stored time order.
- Estimated samples: 27
- Estimated primary values: 5,000,000
- Estimated download bytes: 133,000,000
- Estimated primary bytes: 5,000,000
- Decode path: curl full yearly zip -> Python zipfile (stdlib) -> iterate lines with len>=96 whose first char is J (also U/I if present) -> mag field line[52:54], type line[54] -> keep types in {D,d,V,v} -> decode: digits = int/10 units; '-n' = -n; letter A/B/C + digit = -(10*(1|2|3)+digit) -> write int8 little-endian array. Pure stdlib.
- Novelty kind: new_source
- Measurement type: seismic_event_catalog
- Instrument line: jma_unified_hypocenter_catalog
- Archive collection: www.data.jma.go.jp/svd/eqev/data/bulletin
- Novelty evidence: novelty.py --terms hypocenter magnitude japan: no JMA/hypocenter recipes. The seismic_event_catalog type has only USGS ComCat (earthquake_usgs 16/64, usgs_fdsn_events_large 16/32, usgs_quakes_month) and GlobalCMT f64, none at 8 bits and none from JMA. The registry/pipeline has no 'jma' or 'hypocent' entry (the only 'JMA' hit is a Himawari raster). Strict v2 probe (tools/autocollect/strict_v2.gate_recipe in a /tmp harness) on 4 x ~37k-value prefixes (2001/2008/2016/2023) returns verdict STRONG: production gap -10.35%, nearest family fdist 0.231 (em302 water-column i8, d_bf 0.18, c_top3 0.27), not a clone of anything.
- Homogeneity: One quantity (JMA magnitude), one unit and one 0.1 tick lattice. Pinning to JMA D/d/V/v types excludes Mw and foreign-agency magnitudes. 1998+ only (the post-Oct-1997 unified-network era) keeps one detection/completeness regime. Yearly files are the agency's own release unit.
- Risks: (1) The catalog is produced by JMA with MEXT using university/NIED data. The JMA terms cover website Content, but the page warns that third-party rights may apply to parts of it. No such notice is attached to the hypocenter files. (2) Low-cardinality, near-iid Gutenberg-Richter stream, about 5.1 bits H0, about 1.5x compressible. It probed STRONG, but the full build should re-run the gate. (3) Some years (1998-2010) are smaller (2-4 MB zips, about 80-150k events), which is still far above the floors. (4) 2011 has the Tohoku aftershock surge. That is real data and stays in. (5) Primary volume is modest (about 5 MB) because the catalog is the whole population.
- Probe evidence: HEAD on h2024/h2016/h1990 returned HTTP 200 (8.20 MB / 8.22 MB / 0.34 MB). HEAD on all of 1998-2024 summed to 132,957,342 bytes. The hypo.html page lists 47 zips (h1919..h2024, plus h199701/h199710). 1 MiB range GETs (range honoured) of h2001/h2008/h2016/h2023 decoded to 37-40k lines each. The h2016 member is 30,408,239 bytes uncompressed, about 316k events. The magnitude distribution in the 2016 prefix runs -0.8..6.7 with 63 distinct values; types are V 1930, v 340, blank 77, D 10, B 4, d 1 out of 2,362 lines.

Proposed by the autocollect scout on 2026-12-23 (transcript `.data/pipeline/logs/scout_8bit/scout.20261223_034709_463536.jsonl`).
