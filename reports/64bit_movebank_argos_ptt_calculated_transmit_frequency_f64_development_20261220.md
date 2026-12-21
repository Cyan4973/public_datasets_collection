# Movebank Argos PTT calculated transmitter frequency float64 development

## Outcome

Accepted `movebank_argos_ptt_calculated_transmit_frequency_f64`. For every satellite pass, CLS Argos Doppler processing reports the measured uplink frequency of the animal-borne platform transmitter terminal (PTT), `argos:calcul-freq`. This recipe emits that frequency, one tag deployment per sample.

This family is distinct from the accepted Movebank recipes, which emit:

- e-obs GPS lon/lat f64
- e-obs ACC u16
- MK10 dive depth i16
- GDL3pam pressure u16
- GLS light u8
- Intigeo wet counts u8
- Lotek activity u8

None of those uses Argos diagnostic columns or these 30 data packages. The quantity is new to the corpus: a slowly drifting crystal-oscillator frequency sampled at irregular satellite passes. Related radio-carrier families exist (MAVEN TNF carrier frequency f64, HamSCI WWV Doppler f64, IGS Doppler i32), so the novelty is a new quantity, not a new modality.

## Source and rights

- Source: Movebank Data Repository (DSpace 7), 30 Argos tracking CSV exports. Each is pinned in `scripts/studies.tsv` by handle, item uuid, bitstream uuid, sizeBytes, DSpace MD5 and DOI.
- Pinned CSV bytes: 194,933,392. The largest are:
  - MPIAB Argos white stork tracking: 53,576,363 B
  - NYSDEC Raptor Tracking: 37,281,250 B
  - LBB gull navigation: 23,093,527 B
  - osprey: 22,515,810 B
- License: CC0 1.0 Universal, per item. `dc.rights` must be exactly `['CC0 1.0 Universal']` and `dc.rights.uri` must be the CC0 URI. `check-meta` enforces this on download and on every build, along with the pinned handle, DOI and bitstream identity.
- The study README (e.g. move.743, bitstream 6c605d94) states: "This data file is licensed by the Creative Commons Zero (CC0 1.0) license."
- Items under Attribution-NonCommercial (e.g. move.333) and Attribution 4.0 are not used.

## Shape and conversion

**Natural record.** One natural record is one Argos tag deployment: (study, `tag-local-identifier`, `individual-local-identifier`), sorted by (timestamp, event-id). Deployments are never concatenated or split.

**Token parsing.** Tokens are either 7-decimal MHz (`401.6531393`) or Java E-notation Hz (`4.016772887E8`). Both are parsed exactly with `Decimal`, the MHz form is multiplied by 10^6, the result is rounded once to a double, and written `<d`.

**Dropped and counted, never filled:**

| reason | values |
|---|---:|
| 401.65 MHz placeholder | 105,830 |
| empty token | 3,982 |
| outside the README range 401.620-401.680 MHz (includes 6,644 `401.999999` sentinels and 15,528 edge-channel values at 401.680-401.690 MHz) | 22,186 |
| unparsed | 1,530 |
| same-timestamp equal-value duplicates (in the fox files, one pass repeated per transmission) | 24,727 |

**Deployment rules.** A deployment is kept only if:
- every value lies on the 0.1 Hz lattice;
- at least 80% of values have a non-zero tenth digit;
- it has at least 1,000 values;
- it has at least 10 distinct values.

**Study-level exclusions.** These were excluded up front:
- seven studies dominated by the 0.01 Hz lattice;
- one study on a 1 Hz lattice (move.1560);
- one study with garbage tokens (move.1376);
- four studies whose tokens have the `401.` prefix stripped.

## Accepted output

- Studies downloaded: 30; contributing: 15.
- Deployments seen: 1,015; kept: 150. Of the excluded deployments, 858 were below 1,000 values, 26 were off-lattice or mixed with 0.01 Hz values, and 23 were on a coarser lattice.
- Primary series: `argos_calcul_freq_hz_f64` (float64 LE, IEEE-754, Hz).
- Primary values: 378,960
- Primary bytes: 3,031,680
- Values per sample: min 1,001, median 2,108, max 12,681.
- Stored range: 401,630,312.0 to 401,679,988.4 Hz.
- Taxa: 12 bird species, loggerhead turtle, arctic fox, red fox.
- Passes: 1994-08-06 to 2020-04-19.
- Aggregate SHA-256 of sample bytes in path order: `7b815bd933f2f3fa3f05caa8865c23f63e910c4ccf8c2f4ea2fdab1ff7d7f9c7`
- Strict v2 verdict OK: best_bf 4.225 (`zl.range_pack`), gap_pct 8.25, nearest `tr_ood:crossref_created_ts_u64` at fdist 0.259 (d_bf 0.397, c_top3 0.546), not redundant. No sibling, fill or interleave warnings.

## Judge checks

**Mechanics.** `gate.py` passes with no warnings.

**Reproducibility.** I ran `verify.sh` myself and it passed in 4.5 s. It re-checks the MD5s and re-derives all 150 samples byte for byte through the independent Fraction/int path. `build.sh` reads only local files.

**Bytes.** Checked with stdlib `struct` on all 150 samples:
- Every double has exponent 1051 and is an exact multiple of 0.1 Hz.
- Values cluster at Argos channels around 401.635, 401.652 and 401.672-401.68 MHz.
- No fill: max mode share is 0.025.
- Wide spans (up to 31.8 kHz) come from isolated Doppler-fit outliers; the p1-p99 span is at most 2.5 kHz.
- Consecutive repeats (median 9%) are native Argos carry-forward on passes with too few messages (nb-mes 2, LC B, IQ 00), consistent with the README's IQ definition.

**Rights.** Opened live: DSpace item aae5d565 returns CC0 1.0 Universal plus the CC0 URI and lists the pinned bitstream. The README terms are CC0. All 30 local item JSONs say exactly `CC0 1.0 Universal`.

**Novelty.**
- The term search hits only unrelated Movebank and Argo recipes, with no downstream hits.
- The type, instrument and archive queries return 0, 0 and 0.
- `novelty.py --url` crashes on every URL in this checkout (a tool bug), so I checked by hand: none of the 60 pinned uuids or 30 handles appears in `datasets/`, `attempts/` or the ledger.

**Homogeneity.** One field, one unit and one published 0.1 Hz tick. Older deployments (about 86, mostly 1996-2008) show tenth-digit weights 1:2:1:2:2, which means a 1/16 Hz internal Argos grid rounded to 0.1 Hz. The published tick is unchanged, so I treat this as a processing-era sub-regime, not a separate family.

**Caveats, none blocking:**
- move.1099 has day-resolution timestamps, so equal-value dedup within a day over-removes about 594 values (0.16% of output).
- The README's 2011 range drops edge-channel tags at 401.680-401.690 MHz; two of those deployments would have cleared the floor (about 5.9k values).
- The README-documented restoration of the `401.` prefix was not used; those 4 studies are excluded.
- `401.999999` sentinels are counted as out_of_range rather than as sentinels.
- The manifest description says "13 bird species"; the realized count is 12, and `realized_scope` lists the taxa correctly.
