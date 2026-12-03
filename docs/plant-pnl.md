# Plant P&L & Budget

The **7 P&L** group turns production, labour, scrap and downtime data into a monthly plant P&L against a budget
flexed to actual volume, splits the gap into variances, and puts a dollar value on improvements. Five pages: **Plant
P&L**, **Variance analysis**, **Cost per unit**, **Budget setup** and **Improvement savings**. Both sample companies
carry 12 closed months (November 2025 to October 2026) and a 24-month budget. Every name, price, rate and figure is
fictional. This is a personal project that shows how plant financials work; it is not real P&L data.

Built from the navigation redesign and Plant P&L module spec (Claude Doc), step 2. Decisions:

1. **Five new tables**: `cost_rates`, `selling_prices`, `budget`, `actual_costs`, `savings_log`
   (see [data format](data-format.md)). The budget, rates, prices and savings log are kept per company in SQLite once
   edited, like the action log; actual figures are read only.
2. **Actual quantities come from the app's own data** for every month its logs fully cover: units shipped and revenue
   (order lines x selling prices), hours paid, earned hours and labour cost (labour log, at each operator's wage),
   overtime and downtime (shift log), scrap (job log at standard material). `actual_costs` holds the month-end close: the
   money lines the logs do not have (material bought, maintenance, utilities, indirect labour, other overhead) and the
   months before the logs start. A line given in `actual_costs` for a month is the books of record and wins.
   The sample logs only go back to August 2026 and do not carry the planted problems, so the samples' 12 months are
   all in `actual_costs`; drop a line from it and the P&L picks it up from the logs (tested).
3. **Budget year November to October.** The budget runs 24 months (the year just closed and the next one), so
   "next quarter" (December to February) exists for the what-if. Versions are kept: the last one listed is in force;
   Budget setup can show another, put one in force, edit one into a new version, or import a CSV.
4. **Volume** is units shipped. The flexed budget scales variable lines by actual / budget units; fixed lines stay.
5. **Selling price and product mix** are separate bars, so the variances add up exactly: price is actual revenue vs
   the same units at list price; mix is what is left of the flex on revenue, material and labour when the families
   made differ from the budget's average unit.
6. **Labour savings are matched with the efficiency variance where it arises** (work centre by work centre), so a
   saving on FFG-1 is not hidden by a loss on FFG-2. Only verified savings count; the rest are projections.
7. The what-if moves labour hours above regular crew capacity (minimum crew x shifts x hours x working days) to the
   overtime line, and the Home P&L card warns when the budget needs more than the regular crews.
8. Global filters: sample company applies everywhere; the shift filter applies to the shift split of the variance
   drill-downs. P&L pages have their own month picker (closed months), since the top bar's date range looks forward.

## Calculations

```
Flexed budget (variable line) = budget line x actual units / budget units      fixed lines: budget
Sales volume        = flexed margin - budget margin = (actual - budget units) x budget contribution per unit
Selling price       = actual revenue - units sold x list price (selling_prices)
Product mix         = (revenue at list - flexed revenue) + (flexed material - standard material for the output)
                      + (flexed direct labour - earned hours x standard rate)
Material usage      = allowance - scrap at standard, per work centre (allowance = % of standard material through it)
Material price      = standard value of material used - actual material cost
Labour efficiency   = (earned hours - hours paid) x standard rate
Labour rate         = hours paid x standard rate - actual labour cost (straight time)
Overtime            = flexed overtime premium - actual overtime premium
Overhead spending   = flexed - actual, for maintenance, utilities, indirect labour and other overhead
```

Revenue, material, labour and overtime each telescope to (actual - flexed) of their line, so the bars always sum to
actual margin - budget margin (tested every month for both samples).

**Cost per unit**: conversion cost (direct labour + overtime premium + maintenance + utilities) per earned hour at
each work centre; a family's conversion cost per unit adds its standard hours at each work centre; total adds material
at the month's actual price index. Items take their family's conversion cost and their own standard material.

## Demo scenarios (sheet plant unless noted)

1. **Month-end review.** Plant P&L, October 2026: margin about 1.4 points below budget. Variance analysis: the largest
   bar is labour efficiency, mostly FFG-2 (afternoon shift, feed jams back in the humid weeks; kaizen KZ-02 is in
   sustain). The drill-down opens Labour standards on FFG-2, or Downtime & scrap on FFG-2, then the countermeasure
   log. Material usage is unfavourable on SFG-1 (the glue lot behind kaizen KZ-03).
2. **A kaizen pays back** (sign shop). After the August 5S event in the CNC and laser cell (KZ-03), WC-02's labour
   efficiency variance turns favourable from September; Improvement savings shows the verified saving and how much of
   the favourable labour variance it explains. On the sheet plant, the RDC-1 setup kaizen (KZ-01) is logged as a
   projected saving from December: it counts once its first month closes. *(The spec placed this on RDC-1; its kaizen
   started in November, after the last closed month, so the sign shop carries the "turns favourable" part.)*
3. **Budget what-if.** Budget setup › What-if: volume +15% for December to February creates a new version in force;
   variable lines and the overtime line rise, and the crew capacity check (and the Home P&L card) update.

## Exports

Plant P&L: a one-page P&L summary (PDF: lines, bridge, summary sentence) and the variance table (Excel: P&L,
variances, by work centre, 12-month trend) for an operations review.
