# Cologne Database for Molecular Spectroscopy (CDMS, Univ. zu Köln; CC BY-SA 4.0) SPCAT Line Catalogs: Per-Transition Lower-State Energy ELO (cm-1) and Rest Frequency FREQ (MHz, up to 11 significant digits), One Species Entry per Sample, Float64

- Candidate id: `cdms_molecular_line_catalog_elower_frequency_f64`
- Width: float64
- Quantity: Per-transition lower-state energy ELO (cm-1, 1e-4 lattice; low-cardinality and repetitive) and rest frequency FREQ (MHz, 1e-4 lattice, needs more than float32 precision) of rotational/rovibrational lines of astrophysical molecules.
- Source: https://cdms.astro.uni-koeln.de/classic/entries/
- Resources: https://cdms.astro.uni-koeln.de/classic/entries/catdir.html, https://cdms.astro.uni-koeln.de/classic/entries/c028503.cat, https://cdms.astro.uni-koeln.de/classic/entries/c032504.cat, https://cdms.astro.uni-koeln.de/classic/entries/c094501.cat
- License: CC BY-SA 4.0
- License evidence: https://cdms.astro.uni-koeln.de/classic/
- License quote: Except where otherwise noted, content on this wiki is licensed under the following license: CC Attribution-Share Alike 4.0 International
- Natural record: One CDMS species catalog file c<TAG>.cat, all lines in file order.
- Estimated samples: 590
- Estimated primary values: 16,800,000
- Estimated download bytes: 680,000,000
- Estimated primary bytes: 134,000,000
- Decode path: download.sh: parse catdir.html (1,389 entries), keep entries with at least 1,000 lines (590), curl each .cat and pin size and Last-Modified. build: stdlib fixed-width SPCAT slicing, FREQ cols 1-13 and ELO cols 32-41, float() each value and write struct '<d'.
- Novelty kind: new_quantity
- Measurement type: molecular_line_catalog
- Instrument line: CDMS SPCAT/SPFIT molecular spectroscopy line predictions (University of Cologne; Müller, Endres et al.)
- Archive collection: cdms.astro.uni-koeln.de/classic/entries
- Novelty evidence: novelty.py --terms cdms uni-koeln 'Cologne Database' 'lower state energy': no matches. The nearest families are exomol_state_energy_levels_f64 (state energies) and exomol_trans_einstein_a_f32; no transition-catalog frequency or lower-state-energy family exists.
- Homogeneity: One format and producer, one unit and lattice per series. FREQ and ELO are separate primaries and are not interleaved.
- Risks: The license footer sits on the wiki pages, while the entries directory listing shows no license text. FREQ is sorted, so it may clone sorted f64 families (Fermi TTE times, centroid m/z); ELO is the more likely distinct series. Small ELO values carry float32-sized decimal content. Download is about 680 MB.
- Probe evidence: 2026-12-20: catdir.html returned HTTP 200 and parses to 1,389 entries and 8.60M lines; 590 entries have at least 1,000 lines (8.39M lines). c032504.cat HEAD returned 200 with Content-Length 3,099,440. A range GET on c028503.cat shows lines like '115271.2018 0.0005 -5.0105 2 0.0000 3 -28503'.

Proposed by the autocollect scout on 2026-12-20 (transcript `.data/pipeline/logs/scout_64bit/scout.20261220_000308_336285.jsonl`).
