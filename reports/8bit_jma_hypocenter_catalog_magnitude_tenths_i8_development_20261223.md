# JMA hypocenter catalog magnitude (Mj tenths) int8 development

## Outcome

Accepted `jma_hypocenter_catalog_magnitude_tenths_i8`: one primary int8 series, `jma_mj_tenths_i8`. It holds the JMA magnitude (Mj) of every JMA-located event in the Seismological Bulletin of Japan hypocenter catalog during the unified national network era, from 1 October 1997 to the end of 2024. Each value is the exact signed number of 0.1 magnitude units, and there is one sample per yearly catalog file in stored (origin-time) order.

The family is distinct from the accepted USGS catalogs (`earthquake_usgs`, `usgs_fdsn_events_large`, `usgs_quakes_month`). Those hold USGS ComCat magnitudes, mostly M≥2.5–4 and global, as f64/f32 columns. This recipe holds JMA's own Mj of the complete Japanese microseismicity catalog, down to Mj −1.6, at its native F2.1 resolution. It is the first 8-bit seismic event catalog, locally or downstream.

## Source and rights

- Source: JMA Seismological Bulletin of Japan, hypocenter data, `https://www.data.jma.go.jp/eqev/data/bulletin/hypo.html`
- Files: `h199710.zip` and `h1998.zip` .. `h2024.zip`. That is 28 zips and 133,409,354 bytes, each holding one deflated member of 96-character LF-terminated records, 4,962,227 records in total.
- Pins (`sources.tsv`): zip size, member name, member CRC-32, member size, record count and Last-Modified for every file, plus SHA-256 for h199710 and h1998. `download.sh` records each file's SHA-256 in `download_plan.tsv`.
- Record format: `data/format/hypfmt_j.html`
- License: JMA Legal Notice. Content may be used under Public Data License 1.0, which "is compatible with the Creative Commons Attribution License 4.0", and CC BY 4.0 "may be used in lieu of" those terms. Source citation and an "edited" statement are required, and the manifest carries both: "Source: Japan Meteorological Agency (Seismological Bulletin of Japan, hypocenter data), edited: magnitude column extracted." Neither hypo.html nor readme_e.html carries a dataset-specific rights notice.
- Residual risk: the third-party-rights clause in the PDL. The catalog is computed with MEXT from waveforms supplied by NIED, universities and others, but only JMA's published catalog magnitudes are emitted.

## Shape and conversion

- **Natural record:** one yearly catalog file, JMA's release unit.
- **Kept records:** header `J` with magnitude-1 type (col 55) `D`, `d`, `V` or `v`.
- **Decoding of magnitude 1 (cols 53–54, F2.1):**
  - digit pair → 10·d1+d2
  - `-n` → −n
  - `An`, `Bn`, `Cn` → −(10+n), −(20+n), −(30+n)
  - one undocumented `-0` field (a J/V record on 2016-04-23, flag `a`) → 0, counted as `neg_zero_fields`
- **Dropped and counted per file:** 172,316 records. J:blank 158,780; U:B 13,498; U:blank 21; J:J 11; U:W 4; U:S 1; J:W 1. Magnitude 2 is never used.
- **Fatal everywhere:** an undecodable field, an unknown type or header, a blank value/type mismatch, a malformed record, or an out-of-period date.
- **Homogeneity note:** from April 2016 the catalog adds simplified (k/s) and automatic (A/a) hypocenters, about 60% of kept events in 2016+. This lowers the yearly mode from about Mj 1.0 to about 0.3–0.9. The Mj types, the formula and the 0.1 lattice do not change, and H0 stays within 4.93–5.31 bits.

## Accepted output

| Item | Value |
|---|---|
| Source records | 4,962,227 |
| Primary samples | 28 |
| Primary values / bytes | 4,789,911 / 4,789,911 |
| Minimum sample | 15,536 values (h199710) |
| Median sample | 135,870 values |
| Maximum sample | 307,522 values (h2016) |
| Value range | −16..82 (Mj −1.6..8.2), 98 distinct overall |
| Distinct values per file | 66–90 |
| Most common value | 5 (Mj 0.5), 4.8% overall; 4.0–6.0% per file |
| Negative share | 7.1% overall |

Strict v2 (driver): verdict OK, best_bf 1.558 (top op `zl.fse`), production gap −6.71%. The nearest family is `tr_ood:em302_ping_water_column_amplitude_i8` (fdist 0.265, d_bf 0.19, c_top3 0.28). No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate and verify:** `gate.py` passes with no warnings, and I re-ran `verify.sh` successfully. Every sample is re-derived byte-exactly with the lookup-table decoder, and the index, sha256, min/max and manifest totals agree. `build.sh` reads only local pinned zips.
- **Independent decode:** my own stdlib parser in `/tmp/autocollect/<id>/` matches the samples byte for byte on h1998, h2011, h2016 and h2024. Known events decode correctly: 1998 Ishigaki 77D, 2016 Kumamoto 73D, 2024 Noto 76D, and the Tohoku sequence at 73–76.
- **Stream character:** lag-1 autocorrelation 0.09–0.17. Records are in strict time order (0 inversions in h2003 and h2016). The `-0` record is located and confirmed.
- **Format:** I read hypfmt_j.html myself. The column positions, negative codes and type letters (J/D/d/V/v/W/B/S) match the recipe, and so do the hypocenter flags (K/k/A/S/s/a).
- **Homogeneity probe:** I measured magnitude statistics by col-96 flag for 2015, 2016, 2017 and 2024. The post-2016 shift is a change in completeness level within one Mj scale.
- **Rights:** I opened the JMA Legal Notice, hypo.html and readme_e.html myself. There is precedent for Japanese-government PDL / CC BY data in the accepted JAXA DARTS recipes.
- **Novelty:** term search for hypocenter, JMA and shingen found nothing in the registry or downstream. The JMA host appears only in this recipe. `novelty.py --type seismic_event_catalog` lists only USGS/GCMT recipes at 16/32/64 bits.
  - `novelty.py --url` crashed on a bracketed URL elsewhere in the corpus. This is a tool bug unrelated to this candidate.
  - IDEAM SQI u8 compresses almost identically (d_bf 0.006), but its fdist is 0.318, so it is not a Strict v2 clone. It is radar signal-quality data, a different material.
