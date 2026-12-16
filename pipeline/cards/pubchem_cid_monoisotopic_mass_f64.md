# PubChem Compound Monthly Snapshot 2026-12-01 (NCBI): Computed Monoisotopic Mass per Compound (CID-Mass, column 3), One 500,000-CID Block per Sample, Float64

- Candidate id: `pubchem_cid_monoisotopic_mass_f64`
- Width: float64
- Quantity: PubChem-computed monoisotopic mass (Da) of every live compound, ordered by CID. These are exact sums of most-abundant isotope masses, printed with 8-9 decimals (11 significant digits), so they are genuine f64: 0.004% are float32-exact. The values are strongly structured: 66% exact repeats (isomers share a formula), a lattice of element-mass combinations, and a range of about 1-5000 Da.
- Source: https://ftp.ncbi.nlm.nih.gov/pubchem/Compound/Monthly/2026-12-01/Extras/
- Resources: https://ftp.ncbi.nlm.nih.gov/pubchem/Compound/Monthly/2026-12-01/Extras/CID-Mass.gz, https://ftp.ncbi.nlm.nih.gov/pubchem/Compound/Monthly/2026-12-01/Extras/CID-Mass.gz.md5, https://ftp.ncbi.nlm.nih.gov/pubchem/README
- License: Public domain / no restrictions (NCBI-computed data)
- License evidence: https://ftp.ncbi.nlm.nih.gov/pubchem/README
- License quote: "NCBI itself places no restrictions on the use or distribution of the data contained therein." (Fair Use Disclaimer, PubChem FTP README). The submitter-rights caveat covers deposited data. The monoisotopic mass is computed by PubChem/NCBI from the standardized structure, not deposited.
- Natural record: PubChem's own compound shard convention: one sample per 500,000-CID block (CIDs 1-500000, 500001-1000000, ...), matching the Compound/SDF file boundaries Compound_000000001_000500000 ... Compound_179000001_179500000. Each sample is a multi-MB single-field column block, the shape case law allows for table columns.
- Estimated samples: 359
- Estimated primary values: 105,000,000
- Estimated download bytes: 1,395,883,350
- Estimated primary bytes: 840,000,000
- Decode path: curl the pinned monthly CID-Mass.gz (1,395,883,350 B, md5 6936e32875695984c0fa2cf8d1b3f3a6, snapshot TIMESTAMP 2026/11/30 18:33:02); stream through gzip.open line by line; split on tab: CID, formula, monoisotopic mass, exact mass. float(col3) -> struct '<d', grouped by (CID-1)//500000. Skip/record rows with an empty mass. Column 4 (exact mass) equals column 3 in 97% of rows; drop it as a redundant sibling.
- Novelty kind: new_source
- Measurement type: computed_molecular_mass
- Instrument line: PubChem compound standardization / property computation (NCBI)
- Archive collection: PubChem FTP Compound Monthly Extras
- Novelty evidence: novelty.py --url matches only the host (other NCBI recipes: assembly, gene, GEO, RefSeq, taxdump), never PubChem material. Terms pubchem/monoisotopic: only a trivial staging draft 'pubchem_compound_properties' (one aspirin API response, slated for cleanup), with nothing in the registry, ledger or downstream. No computed-molecular-property f64 family exists. New measurement_type computed_molecular_mass has 0 members.
- Homogeneity: One field, one unit (Da), one computation (PubChem standardization + monoisotopic mass) and one snapshot. All blocks share the same generation process; later CID ranges skew toward larger synthetic and vendor molecules but keep the same lattice and precision. Do not mix in exact mass, XLogP or other columns.
- Risks: Rule-8/catalog judgment: one value per compound, so the recipe depends on the case-law allowance for multi-MB single-field column blocks. The 500k-CID blocks mirror PubChem's SDF shards, but a judge may still read this as catalog extraction. It is a deterministic computed property, though it is native in the published file. Strict v2 risk against decimal-rounded f64 catalog families (geonames etc.) is moderate; the heavy exact-repeat structure (zlib 1.59x on the raw prefix) should differ. Monthly snapshot retention is unknown: monthly dirs back to 2026-09-01 exist now, and if 2026-12-01 rotates out the recipe must re-pin. The full column is about 840 MB; if it exceeds 1 GB, cap at a CID boundary.
- Probe evidence: Directory listing of Compound/Monthly/2026-12-01/Extras shows CID-Mass.gz 1.3G with .md5. HEAD gives Content-Length 1395883350. One-byte range GET with -L returned 206. A 4 MB prefix decompressed to 310,709 rows (CID 1-341,819): float32-exact 3.9e-5, distinct fraction 0.342 (top value 170.130679813 repeated 201x), mono != exact in 2.98% of rows, zlib-9 ratio 1.585. Max CID shard in SDF listing is Compound_179000001_179500000.

Proposed by the autocollect scout on 2026-12-16 (transcript `.data/pipeline/logs/scout_64bit/scout.20261216_081907_458114.jsonl`).
