# FCC PRS spectrum clock-auction bid prices (USD, uint32)

Every bid price from the round-by-round bid tables of eight FCC forward
spectrum license auctions run in the ascending-clock format. The FCC
publishes these tables on its Auctions Public Reporting System (PRS):
<https://auctiondata.fcc.gov/public/projects/auctionN> for 102-113, and the
`forward-bids` report of project 1000
(<https://auctiondata.fcc.gov/public/projects/1000/reports/forward-bids>) for
Auction 1002, the forward auction of the 600 MHz Broadcast Incentive Auction. There is one sample
per auction, stored as little-endian `uint32` whole US dollars per license or
block.

| Auction | Band | File / column | Rounds | Bids | Min | Max |
|---|---|---|---|---|---|---|
| 102 | 24 GHz (clock phase, 2019) | bids.csv / bid_amount | 91 | 109,570 | 200 | 45,225,000 |
| 103 | upper 37/39/47 GHz (clock phase, 2019-20) | bids.csv / bid_amount | 104 | 187,507 | 1,000 | 43,173,000 |
| 105 | 3.5 GHz CBRS PAL (2020) | bids.csv / price | 76 | 654,028 | 1,000 | 57,280,000 |
| 107 | 3.7 GHz C-band (clock phase, 2020-21) | clock_bids.csv / bid_amount | 97 | 134,912 | 1,000 | 609,592,000 |
| 108 | 2.5 GHz (2022) | bids.csv / price | 73 | 665,637 | 500 | 17,632,000 |
| 110 | 3.45 GHz (clock phase, 2021-22) | clock_bids.csv / price | 151 | 197,826 | 1,000 | 287,736,000 |
| 113 | AWS-3 (2026) | bids.csv / price | 72 | 29,445 | 1,000 | 974,199,000 |
| 1002 | 600 MHz Broadcast Incentive Auction forward clock (2016-17) | forward-bids.csv / bid_amount | 4 stages, 87 stage-rounds | 145,638 | 5,000 | 548,838,000 |

The output is 8 samples: 2,124,563 values and 8,498,252 bytes. The download is
68,283,963 bytes (seven zips, 47,803,020 bytes, plus the 20,480,943-byte 1002
CSV).

Auction 1002 uses the same bid-file schema as 102, 103 and 107 plus a `stage`
column. Besides simple and switch bids it has a few all-or-nothing (`AON`,
`AON+`, 121 rows) and `Backstop` (8 rows) bids; all are kept like every other
processed bid. Its most frequent value fills 0.7% of the sample.

## What a value is

The FCC file formats define the field as an Integer in whole dollars. For 107,
`bid_amount` is the "Requested price for each block". For 113, `price` is the
"Price associated with the bid". In a clock round, a bid's price is either the
round clock price, an intra-round price point between the start-of-round and
clock prices, the price of a switch bid, or the start-of-round price of a
quantity-0 drop bid. The bid file also lists the system-submitted "missing
bids" (quantity 0 at the round's lowest price). The FCC lists all of these as
bids processed in the round, so all rows are kept. Clock prices rise 10-20%
per round, rounded to $1,000 ($100 for small values). In every sample the most
frequent value fills at most 7.5% of the values.

## Ordering

The FCC publishes 102, 105, 108, 110 and 113 in descending round order, and
103, 107 and 1002 in ascending order. Auction 1002 ran in four stages (the
clearing target was lowered between stages) and restarts its round numbers in
each stage: stage 1 has 27 rounds, stages 2 and 3 one round each, stage 4 has
58 rounds. The sort key is therefore (stage, round); the other files have no
stage column and are treated as one stage. The build stable-sorts every file
by (stage, round) ascending and keeps the published intra-round row order.
Each sample therefore reads chronologically, round by round.

## Exclusions (homogeneity)

- **101 (28 GHz)** was a simultaneous multiple-round auction. Its
  `new_bids.csv` holds free bid amounts for individual items, placed 1-9
  increments above a minimum acceptable bid. That is a different price
  generation process from clock prices, so it is dropped rather than used to
  pad the sample count.
- **903 and 904** are reverse/subsidy (CAF-II, RDOF) auctions and are
  excluded.
- **83, 99 and 100** are small FM-translator / AM-revitalization auctions
  (11-43 items, provisionally-winning-bid format), and **109 and 112** are
  broadcast auctions that list no bid files. None publishes a forward clock
  bid table for spectrum licenses.
- From **project 1000** only the forward-auction bids (Auction 1002) are
  kept. Its reverse-auction reports (Auction 1001, broadcaster relinquishment
  prices that descend) and its assignment-phase reports are different price
  processes.
- The assignment-phase bid files (102, 103, 107, 110) are excluded. So are
  start-of-round, clock, net and results price columns.

## Validation

`auctions.tsv` lists, per auction, the URL, the container (`zip` or `csv`),
the pinned size and sha256, the price column, the data-row count and the
exact header; `download.sh` builds every URL from it. For zips it checks the
PK magic and that the zip holds exactly one CSV member of the expected name.
For the 1002 CSV it checks that the body is plain text. For both it checks the
exact pinned header (UTF-8 BOM stripped), the auction id at the start of the
first data row, and the exact data-row count. The 1002 report endpoint is
dynamic (its page shows `downloadable_cutoff: 9000`), so a truncated or capped
response fails the row-count check; two fetches on 2026-12-21 returned
byte-identical files, so its sha256 is pinned as well.
The server sends no Content-Length and ignores Range. A `.part` is resumed
with `-C -` when possible and refetched from zero otherwise, with stall
detection through `--speed-limit/--speed-time`.

`build.sh` rejects any non-integer, signed, blank or out-of-range (> 2^32-1)
price, any ragged row, and any row count that differs from the pin.
`verify.sh` re-derives every sample independently, using DictReader, a
Decimal whole-dollar check and per-(stage, round) bucketing. It compares bytes, index
fields and manifest totals, and rejects degenerate samples: fewer than 100
distinct values, or one value filling at least 80%.

## License

These are FCC records on the FCC's own reporting system, and US federal
government works are not subject to copyright (17 U.S.C. 105). Neither the
PRS pages nor the per-auction file-format PDFs carry a license or terms
notice. The FCC open-data statement in FCC-24-136 Appendix C applies to
Measuring Broadband America, not to auctions, so this recipe does not rely on
it.

## Scope limits

The live PRS projects are 83, 99, 100, 101-103, 105, 107-110, 112, 113, 903,
904 and 1000; 104, 106, 111 and 114-118 return 404. The eight kept auctions
are the forward clock bid tables found there; the exclusions above give the
reason for each of the others. Older auctions on the legacy auction-results
host were not reachable from this build. Eight natural samples is a small
count.
