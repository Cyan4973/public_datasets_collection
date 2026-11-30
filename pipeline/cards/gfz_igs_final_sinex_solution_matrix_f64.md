# GFZ Final Product Series for the IGS (CC BY 4.0): Daily GNSS Network Solution SINEX Variance-Covariance Matrices (SOLUTION/MATRIX_ESTIMATE L), Float64

- Candidate id: `gfz_igs_final_sinex_solution_matrix_f64`
- Width: float64
- Quantity: Lower-triangular a-posteriori variance-covariance matrix of GFZ's daily final IGS network solution (EPOS.P8). It covers about 600 parameters (satellite antenna offsets, station XYZ, Earth-rotation terms), i.e. about 181,000 entries per day. The diagonal holds formal standard deviations (e.g. .38661883175088147E-8). Off-diagonals span about 1e-8 to 1e-16 and are printed as 17-significant-digit E-notation, so they need full binary64.
- Source: https://dataservices.gfz.de/10.5880/gfz.1.1.2020.002/gfz-final-product-series-for-the-international
- Resources: https://isdc-data.gfz.de/gnss/products/final/, https://isdc-data.gfz.de/gnss/products/final/w2300/GFZ0OPSFIN_20240350000_01D_01D_SOL.SNX.gz, https://isdc-data.gfz.de/gnss/products/final/w2321/GFZ0OPSFIN_20241820000_01D_01D_SOL.SNX.gz
- License: CC-BY-4.0
- License evidence: https://api.datacite.org/dois/10.5880/gfz.1.1.2020.002
- License quote: DataCite record for doi:10.5880/GFZ.1.1.2020.002 'GFZ final product series for the International GNSS Service (IGS)': rightsList = [{'rights': 'Creative Commons Attribution 4.0 International', 'rightsIdentifier': 'cc-by-4.0'}]. The description says: 'The solution series contains daily files ... station coordinates (GFZ0OPSFIN_<yyyyddd>0000_01D_01D_SOL.SNX.gz, data format: snx ...)'.
- Natural record: One daily GFZ0OPSFIN_YYYYDDD0000_01D_01D_SOL.SNX.gz solution file. The sample is its complete SOLUTION/MATRIX_ESTIMATE L block expanded to the n(n+1)/2 lower triangle in row-major order (blank entries are zero per the SINEX spec; the probed block was fully dense).
- Estimated samples: 122
- Estimated primary values: 22,000,000
- Estimated download bytes: 270,000,000
- Estimated primary bytes: 177,000,000
- Decode path: curl about 122 pinned daily SNX.gz files (2024, every 3rd day; 2.1-2.2 MB each) from the isdc-data.gfz.de week directories. Python gzip, then line-parse between '+SOLUTION/MATRIX_ESTIMATE L' and '-SOLUTION/MATRIX_ESTIMATE L'. Fields are PARA1 PARA2 followed by up to 3 E-format values for columns PARA2..PARA2+2. Get n from SOLUTION/ESTIMATE (check it against the max index), fill the triangle, and write '<d'. Exclude MATRIX_APRIORI. Pure stdlib.
- Novelty kind: new_quantity
- Measurement type: geodetic_solution_covariance
- Instrument line: gfz_epos_p8_igs_final_daily_network_solution
- Archive collection: isdc-data.gfz.de/gnss/products/final
- Novelty evidence: novelty.py --url https://isdc-data.gfz.de/gnss/products/final/ --terms sinex 'covariance matrix' 'correlation matrix': same host only (the GRACE-FO FGM and ACH1B recipes, which are unrelated L1B products). The only term hit is the ledger card esa_igs_final_daily_sinex_normal_equations_f64, screened out solely on ESA rights. This candidate uses a different analysis centre (GFZ) with an explicit CC BY 4.0 DOI, and a covariance block rather than normal equations. novelty.py --type geodetic_solution_covariance --archive isdc-data.gfz.de/gnss/products: 0/0. The accepted IGS clock recipe uses different files (CLK) from a different producer.
- Homogeneity: One producer (GFZ AC), one software (EPOS.P8), one product (final daily SOL.SNX), one block type (MATRIX_ESTIMATE L), and one year (2024), all with the same SNX 2.02 layout. The parameter count varies by day, which only changes the matrix size. Do not mix in repro3 (GFZ2R03FIN, ~918 params) or the APRIORI blocks.
- Risks: (1) The block header says 'L CORR' with stddevs on the diagonal, but the off-diagonal magnitudes (1e-12..1e-16) look like covariances. The builder must document the actual semantics; it stays one homogeneous quantity either way. (2) zlsim: dense full-mantissa decimal f64 could sit near existing dense f64 families (gravity harmonics, Matrix Market, IGS clocks). The decade spread and triangle structure should differ, but this is unproven. (3) I probed only the first ~22k lines of one matrix. (4) The ESA sibling card was screened out on rights, not material, so that precedent says nothing about byte breadth.
- Probe evidence: Directory listing https://isdc-data.gfz.de/gnss/products/final/ is live (weeks w2125 to present). w2300 has 7 daily SOL.SNX.gz files (2.1-2.2M each) next to SP3/CLK/ERP. One-byte range GET on w2321 GFZ0OPSFIN_20241820000_01D_01D_SOL.SNX.gz: HTTP 206. I range-fetched the first 1.0 MB of GFZ0OPSFIN_20240350000 and partially inflated it: header '%=SNX 2.02 GFZ 24:045:48900 COM 24:035:00000 24:036:00000 P 00600'. Blocks: SOLUTION/APRIORI (602 params), MATRIX_APRIORI L CORR, SOLUTION/ESTIMATE, then '+SOLUTION/MATRIX_ESTIMATE L CORR' with rows like '2 1 .1612986358528064E-12 .45158614562687247E-8'. All tokens are 21 characters; 66,936 values were decoded through row 366, all non-zero. DataCite confirms cc-by-4.0.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_64bit/scout.20261130_084233_784074.jsonl`).
