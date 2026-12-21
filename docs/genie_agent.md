# Genie Agent: Quote-to-ARR Assistant

This document records how the Genie Agent is set up, so it can be reviewed and recreated. Genie Agents are configured in the Databricks UI and are not stored in Git, so this file is the source-controlled record of the setup. 

## Purpose

Answer ARR and reconciliation questions in plain language, using the same governed definitions as the dashboard and the app. ARR, GRR, and NRR always come from the metric view `quote_to_arr.gold.mv_arr_metrics`. 

### Setup

| Setting | Value |
|---|---|
| Name | Quote-to-ARR Assistant |
| Description | Answer ARR and reconciliation questions from the governed ARR metric view. |
| SQL warehouse | The workspace serverless SQL warehouse |
| Genie Code suggestions | Rejected, so the context is exactly what this file lists |

### Data sources

| Object | Type | Used for |
|---|---|---|
| `quote_to_arr.gold.mv_arr_metrics` | Metric view | ARR, opening ARR, movements, net new ARR, GRR and NRR |
| `quote_to_arr.gold.vw_published_reconciliation` | View | Calculated ARR compared with published ARR, by month |
| `quote_to_arr.gold.vw_crm_billing_reconciliation` | View | Contracted ARR (CRM) compared with billed ARR, by won deal |

## General instructions

```
Scope: a fictional B2B software company. All data is synthetic.

ARR metrics
- Always use the metric view quote_to_arr.gold.mv_arr_metrics for ARR, opening ARR,
  new, expansion, contraction, churn, net new ARR, GRR and NRR. Read every measure
  with MEASURE(). Never calculate these from other tables.
- ARR, opening ARR and the retention amounts are balances. Never add them across
  months. For a period of several months, report ARR for the last month of the
  period. The metric view does this automatically when month is not in GROUP BY,
  so do not wrap MEASURE() in SUM or AVG.
- New, expansion, contraction, churn and net new ARR add up across months.
- GRR and NRR come only from MEASURE(grr) and MEASURE(nrr). Never average them.
  Show them as percentages with 2 decimals. They are N/A (NULL) for the first 12
  months of data, through November 2025.
- Reported months are December 2024 to November 2026. "Latest month" or "now"
  means November 2026 (month = DATE '2026-11-01'). month is the first day of
  the month.
- "Region" means region_at_time unless the user asks for the current region,
  then use region_current. Both give the same company total.
- Contraction and churn are stored as positive amounts and are subtracted in
  net new ARR.
- Unassigned in vp_name or manager_name is a rep with no manager in the CRM.
  Include it in roll-ups so they total to company ARR.

Reconciliation
- vw_published_reconciliation: one row per month. variance = published minus
  calculated. check_status is Pass when the absolute variance is 1.00 or less.
- vw_crm_billing_reconciliation: one row per won deal. variance = contracted
  minus billed. match_status is Match, Not billed or Amount mismatch.

Format currency in USD with no decimals.
```

## Example SQL queries

### What are ARR, net new ARR, GRR and NRR for the latest month?

```sql
SELECT 
    MEASURE(total_arr) AS arr,
    MEASURE(net_new_arr) AS net_new_arr,
    MEASURE(grr) AS grr,
    MEASURE(nrr) AS nrr
FROM quote_to_arr.gold.mv_arr_metrics
WHERE month = DATE '2026-11-01';
```

### Show the ARR bridge for Q3 2026

```sql
-- A period without month in GROUP BY: opening ARR is the first month, ARR the last month, movements are summed.
SELECT
    MEASURE(total_opening_arr) AS opening_arr,
    MEASURE(total_new_arr) AS new_arr,
    MEASURE(total_expansion_arr) AS expansion_arr,
    MEASURE(total_contraction_arr) AS contraction_arr,
    MEASURE(total_churn_arr) AS churn_arr,
    MEASURE(total_arr) AS closing_arr,
    MEASURE(net_new_arr) AS net_new_arr
FROM quote_to_arr.gold.mv_arr_metrics
WHERE month BETWEEN DATE '2026-07-01' AND DATE '2026-09-01';
```

### What is ARR by VP for the latest month?

```sql
SELECT 
    vp_name,
    MEASURE(total_arr) AS arr
FROM quote_to_arr.gold.mv_arr_metrics
WHERE month = DATE '2026-11-01'
GROUP BY vp_name
ORDER BY arr DESC;
```

### Which months failed the published ARR check?

```sql
SELECT
    month,
    calculated_arr,
    published_arr,
    variance
FROM quote_to_arr.gold.vw_published_reconciliation
WHERE check_status = 'Fail'
ORDER BY month;
```

### Which won deals do not match billing?

```sql
SELECT
    opportunity_id,
    account_id,
    close_date,
    contracted_arr,
    billed_arr,
    variance,
    match_status
FROM quote_to_arr.gold.vw_crm_billing_reconciliation
WHERE match_status <> 'Match'
ORDER BY opportunity_id;
```

## Common questions

- What was ARR last month, and how did it change?
- Which region grew ARR the most in 2026?
- Which months failed the published ARR check?

## Test results

Each question was asked in a new chat, and the generated SQL was checked. Tested on 2026-12-20.

| # | Question | Expected answer | Result |
|---|---|---|---|
| 1 | What was total ARR in November 2026? | 6,620,400 | Pass, used `MEASURE()` |
| 2 | What was our total ARR for September through November 2026? | 6,620,400 (November, the last month of the period). Adding the three months would give 19,105,800, which is wrong | Pass, used `MEASURE()` and did not add months |
| 3 | What was NRR in November 2026? | 104.51% | Pass, used `MEASURE()` |
| 4 | Which region had the highest ARR in November 2026? | East, 2,526,600 | Pass, used `MEASURE()` |
| 5 | Which month failed the published ARR reconciliation, and by how much? | October 2026, published 60,000 higher than calculated | Pass |
| 6 | Which won deals don't match billing? | `OPP-90002` Not billed (60,000), `OPP-90003` Amount mismatch (4,800) | Pass |

Question 2 is the key test. ARR is a balance, so a question about several months must return the last month, not a total. All six passed without changes to the instructions.

## Maintenance

- The instructions name November 2026 as the latest month. Update that line, the example queries and the expected answers when the data covers a later month.
- If a metric definition changes, change the metric view first. The agent reads measures from it and does not repeat the formulas.
- After any change to the instructions, rerun the six test questions and update the table above.
