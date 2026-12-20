# generalitat_xvpca_hourly_ozone_ug_m3_u8

- Date: 2026-12-20
- Status: rejected
- Candidate dataset: Generalitat de Catalunya XVPCA automatic air-quality stations, hourly O3 (µg/m3, integer), one station-calendar-year per sample, uint8
- Source: https://analisi.transparenciacatalunya.cat/resource/tasf-thgu (Socrata SODA; view metadata https://analisi.transparenciacatalunya.cat/api/views/tasf-thgu.json)
- Why it looked promising: a new source and a new measurement type at u8. The scope is large: 541,755 O3 station-days dated before 2026-01-01, 91 stations, 1,609 station-years, median 360 days each, about 13 M hourly values. Licence: Llicència oberta d'ús d'informació - Catalunya, attribution 'Departament de Territori, Habitatge i Transició Ecològica'. Integer values sit on a 1 µg/m3 lattice.
- Failure class: not novel (Strict v2 clone, verdict WEAK)
- What happened: source probes confirmed a clean decode path:
  - Projected CSV per year, ordered by codi_eoi,data,:id, with a $limit=50000 page per year (the largest year has 19,246 rows).
  - Duplicates: 123 station-days, all at 08019060 Barcelona (Navas) in Aug-Dec 2025. The 'µg/m3' row is empty and the 'ug/m3' row holds the values.
  - Values above 255: 32 station-days, about 20 station-years, maximum 384.
  - Non-integer values: only in 2026 (43014002), so a cutoff of data < 2026-01-01 excludes them.
  - 43 rows have magnitud 14 with a null contaminant.

  Before authoring the recipe, I built 14 probe station-years as u8 hourly series in time order with null hours dropped. They cover traffic, background and industrial stations, urban to rural, 1998-2024, about 8,100-8,660 values each. Running `tools/autocollect/zlsim.py gate` on a scratch manifest pointing at them returned WEAK.
- Evidence: the gate matched the series to tr_ood:fof2_0p1mhz_u8 (hourly ionosonde foF2) with fdist 0.1156, d_bf 0.0138, c_top3 0.0157, gap_new -0.35% and gap_existing -0.13%. All four clone conditions hold. The nearest local family is ncei_idd_ionosonde_hourly_critical_frequency_u8:fof2_0p1mhz_u8 at fdist 0.0941. Candidate figures: best_bf 1.5136, top op zl.range_pack, mode_share 0.076. The other neighbours are the foxi/foEs/fbEs ionosonde u8 series (fdist 0.16-0.38). Both series are smooth hourly diurnal cycles with seasonal amplitude modulation, which explains the clone verdict.
- Logs: /tmp/autocollect/generalitat_xvpca_hourly_ozone_ug_m3_u8/gate.json, gate.out, probe_csv/ (scratch; no staging recipe written, no download.sh run)
- Decision: rejected. Every primary series would be a Strict v2 clone of an existing u8 family. Width tricks cannot fix that, and selecting only the stations that happen to pass would be gaming the gate.
- Retry conditions: retry only if the Strict v2 reference library changes so that hourly foF2 and the other smooth diurnal u8 families no longer match. Rerun the probe gate on the same 14 station-years first. Other pollutants or widths from this portal need their own novelty check; downstream already has air_o3/air_no2 at u16/u32.
