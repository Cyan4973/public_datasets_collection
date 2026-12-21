# German Marktstammdatenregister (Bundesnetzagentur, DL-DE-BY-2.0) Pinned Gesamtdatenexport 2026-10-01: Per-Solar-Unit Gross Installed PV Capacity (EinheitSolar/Bruttoleistung, kWp to 0.001, stored exactly as integer watts, 1 W to >9 MW) of ~6.5M Registered PV Units, One Published EinheitenSolar_N.xml Export File (or Commissioning Year) per Sample, UInt32

- Candidate id: `mastr_einheiten_solar_bruttoleistung_w_u32`
- Width: uint32
- Quantity: Gross nameplate (module peak) capacity of each registered photovoltaic generation unit in Germany, in watts (published kW with exactly 3 decimals x 1000)
- Source: https://www.marktstammdatenregister.de/MaStR/Datendownload
- Resources: https://download.marktstammdatenregister.de/Stichtag/Gesamtdatenexport_20261001_26.1.zip, https://download.marktstammdatenregister.de/Stichtag/Dokumentation%20MaStR%20Gesamtdatenexport%2001-10-2026.zip
- License: Datenlizenz Deutschland – Namensnennung – Version 2.0 (DL-DE-BY-2.0)
- License evidence: https://www.marktstammdatenregister.de/MaStR/Datendownload
- License quote: Gesamtdatenauszug vom 01.10.2026 Download Daten [ZIP / 3.142.869 KB] Beschreibung des Exports [ZIP / 1.372 KB] Typ: XML Letzte Aktualisierung: 01.10.2026 03:30:15 Lizenz: Datenlizenz Deutschland – Namensnennung – Version 2.0
- Natural record: One published export member EinheitenSolar_N.xml (N = 1..66, about 98k units each, ~325-370 MB UTF-16 XML), or alternatively one commissioning year (Inbetriebnahmedatum). One value per <EinheitSolar> element, in file order.
- Estimated samples: 66
- Estimated primary values: 6,500,000
- Estimated download bytes: 1,100,000,000
- Estimated primary bytes: 26,000,000
- Decode path: The pinned Stichtag zip is plain (non-zip64; 440 entries, central directory at offset 3,218,251,631). The 66 EinheitenSolar_*.xml members are contiguous: local headers run from offset 673,446,492 to about 1,772,179,903, compressed 1,098.7 MB, uncompressed 22.36 GB. Download that one byte range with curl -r (resumable), plus the 46 KB central-directory tail for verification. In Python, walk the local headers, inflate each member with zlib.decompressobj(-15) in streaming chunks, and decode UTF-16LE (BOM ff fe) incrementally. Regex or iterparse <Bruttoleistung>x.xxx</Bruttoleistung>, then int(round(Decimal(x)*1000)), checking the value has exactly 3 decimals. Pack as little-endian uint32.
- Novelty kind: new_source
- Measurement type: generation_unit_installed_capacity
- Instrument line: bnetza_mastr_einheit_solar
- Archive collection: marktstammdatenregister.de/Gesamtdatenexport
- Novelty evidence: novelty.py --terms mastr marktstammdaten: no match in recipes, registry, ledger or downstream. --type generation_unit_installed_capacity: 0. --archive marktstammdatenregister.de: 0. The energy vocabulary covers load series, plant hourly generation, dispatch, frequency, PMU, prices and PV string current, but no register of per-unit installed capacity.
- Homogeneity: Single unit type (EinheitSolar, Energietraeger solar), single field (Bruttoleistung, the module-peak gross capacity), single unit (W after exact x1000). Do not mix in Nettonennleistung, inverter power (ZugeordneteWirkleistungWechselrichter) or storage/wind members; those are separate quantities. The values are a product lattice (module count x module wattage), with strong modes at 600/800 W balcony PV, residential 3-30 kWp, and a long tail of MW-scale parks.
- Risks: (1) Width honesty: most units are under 65.5 kWp. Probed member 1 (older units) had ~10% of values > 65,535 W, member 40 (2023-24 units) 1.5%. Values reach 9.2 MW and above, so u32 is the minimal lossless native width, but a judge could call the upper bytes thinly used. (2) Download is ~1.1 GB, and parsing 22 GB of UTF-16 XML in pure Python is slow (an estimated 30-90 min); it must be streamed and needs a generous build time limit. (3) Shard files are export partitions of a register. If the judge prefers semantic partitions, use commissioning year instead (about 27 samples, 2000-2026). (4) The old Stichtag exports on the site are pinned snapshots, but older ones may be removed eventually.
- Probe evidence: Download page live (HTTP 200) and lists dated Stichtag exports with the DL-DE-BY-2.0 licence line. Fetched the last 400 KB of the 2026-10-01 zip: EOCD parsed, 440 entries. Totals: EinheitenSolar 66 files, 1,098 MB compressed / 22,358 MB uncompressed; EinheitenStromSpeicher 29 files; AnlagenStromSpeicher 29 files. Range-fetched 300 KB at EinheitenSolar_1 and 3 MB at EinheitenSolar_40 and inflated them. UTF-16 XML confirmed, <Bruttoleistung>3.960</Bruttoleistung> etc. Member 40 slice: 18,092 units, range 1-9,211,770 W, 1,826 distinct values, top values 600 W x1,029 and 800 W x976, 1.5% > 65,535, zlib 2.23x. Member 1 slice: 1,629 units, e.g. 350,730 / 567,920 / 131,760 W.

Proposed by the autocollect scout on 2026-12-21 (transcript `.data/pipeline/logs/scout_32bit/scout.20261221_123737_824492.jsonl`).
