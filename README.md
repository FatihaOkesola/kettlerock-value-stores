# Kettlerock Value Stores

Kettlerock Value Stores is a fictional Canadian dollar-store chain: 40 stores in Ontario, Quebec and Atlantic Canada at the Q3 FY2027 close, with two more committed, majority-owned by a private equity firm and selling at fixed price points from $1.25 to $6.00. This repository builds the company's data and then uses it for one FY2028 planning season, told in seven chapters across FP&A and strategic finance.

**The company and its data are fictional.** Every table is synthetic. The engine generates it from parameters calibrated to public sources: Dollarama and Dollar Tree filings, Statistics Canada and Bank of Canada data, provincial minimum wages and retail laws, and the M5 retail sales dataset. No row describes a real store, customer or transaction. Where a figure is a Kettlerock assumption rather than a calibrated one, it is labelled as authored.

## What is here

| Folder | Contents |
| --- | --- |
| `00_company/` | The design specification: the company, its accounting, planning model, data model and checks |
| `01_calibration/` | How retail behaves: every external figure used, with its source, and every engine parameter with its value, range and rationale |
| `02_engine/` | The Python engine that generates the data, its tests, a walkthrough notebook, and the published dataset in `02_engine/data/` |
| `03_ch0_where_we_stand/` onward | The planning season, one folder per chapter, each written in the voice of the role that leads it |

## The data

The history runs daily from February 2024 to the Q3 FY2027 close (31 October 2026): traffic, sales by category and item, cost of goods and inventory, store and company costs, capital spending, a monthly P&L, cash flow, balance sheet and leverage covenant. Beside the actuals sit five plan versions (two budgets, a long-range plan and two forecasts), each built only from what was known on its own date.

The published tables are in `02_engine/data/` as Parquet files, with a data dictionary that defines every column, a manifest of hashes, and the release report: every reconciliation check, with its result. `02_engine/data/README.md` explains how to read them in Python or load them into PostgreSQL.

## What is withheld, and why

Some drivers of the history are hidden: events drawn from a published menu, such as a competitor opening or a supplier cost increase, and the true values of a few behavioural parameters. They were drawn once from a private random seed and sealed before any history was built; the hashes of the seed and the sealed file are published in `02_engine/commitment/`. The analysis has to diagnose what happened from the data alone, as a finance team would.

The data itself is public now and can be verified by anyone (`python -m kettlerock_engine.checks`). Regenerating it from scratch needs the seed, which is released with the sealed file after the season. Anyone can then recompute the published hashes and rebuild every table.

## The planning season

| Chapter | Question |
| --- | --- |
| 0. Where we stand | How is FY2027 tracking against budget, why, and what must Q4 deliver? |
| 1. The $1.25 problem | How should Kettlerock protect margin when costs rise but price points are fixed? |
| 2. Fix, move or close | Which stores should be renewed, fixed, relocated or closed? |
| 3. Cash before Christmas | How can peak borrowing fall without losing holiday sales? |
| 4. Grow or protect | How many openings a year can the business afford under its covenant? |
| 5. Go west? | Should growth go to Western Canada or to more stores in the East? |
| 6. Ready to sell | Which initiatives create the most exit value for the owner? |

## Tools

Python (pandas, NumPy, pyarrow, pytest), PostgreSQL and Jupyter.
