# Requirements and Design

This document defines what the project reports, how each metric is calculated, and how the data is structured. If code and this document disagree, the difference must be resolved before release.

All data is synthetic, the users are illustrative, and every data issue in Section 4 was planted on purpose so that the checks can be proven to catch it.

## 1. Purpose

A deal starts as a CRM opportunity, becomes a billed subscription, and ends up in reported ARR.

**Business question:** <br> 
What moved ARR, which region and sales team owns it, and do the CRM, billing and published figures agree?

**Users (illustrative):**
- Finance leader
- Regional Sales lead
- Reporting owner

## 2. Requirements and Metric Definitions

### 2.1 Requirements 

| ID | Requirement | Acceptance criteria |
|---|---|---|
| R1 | Show ARR, net new ARR, GRR, NRR, bookings and win rate for a selected month, region and segment | All KPIs follow the filters. A metric that cannot be calculated shows N/A |
| R2 | Show a bridge from opening to closing ARR | Opening ARR plus new and expansion, minus contraction and churn, equals closing ARR |
| R3 | Drill down from a movement to its accounts | The accounts add up to the movement total |
| R4 | Roll ARR up by VP, manager and rep | The total equals company ARR, including any "Unassigned" line |
| R5 | Report ARR by region at the time, or by current region | Both options give the same company total |
| R6 | Compare calculated ARR with published ARR each month | A month shows Pass when the variance is 1.00 USD or less in either direction, and Fail otherwise |
| R7 | Compare contracted ARR (CRM) with billed ARR for each won deal | Each deal shows Match, Not billed or Amount mismatch |
| R8 | Use one governed definition for each ARR metric | ARR, GRR and NRR values in all three tools come from the metric view |
| R9 | Show signed-in users only the region they are assigned | The app's own identity sees no rows in this view |
| R10 | Show which reports and app views are used | Each report has a usage status. Each app view is logged |

**Tools:** Dashboard, Genie Agent, and the Streamlit app.

### 2.2 KPI Tree

```
ARR
  Net new ARR
    + New
    + Expansion
    - Contraction
    - Churn
  Retention
    GRR (can we keep what we have?)
    NRR (does the base grow without new customers?)
  Sales drivers
    Bookings
    Win rate
  Trust
    Published variance
    CRM to billing variance
```

### 2.3 Metric Definitions

| Metric | Definition | Across months |
|---|---|---|
| MRR | Sum of `mrr_amount` for subscriptions active at month end | Never sum |
| ARR | MRR x 12. **Billing is the source of truth** | Never sum. Use the latest month |
| New ARR | ARR of an account that had none last month | Sum |
| Expansion | Increase in ARR for an existing customer | Sum |
| Contraction | Decrease in ARR for an account that is still a customer | Sum |
| Churn | Last month's ARR for an account that now has none | Sum |
| Net new ARR | New + Expansion - Contraction - Churn | Sum |
| GRR | SUM(smaller of ARR now and ARR 12 months ago) / SUM(ARR 12 months ago) | Recalculate |
| NRR | SUM(ARR now, for accounts with ARR 12 months ago) / SUM(ARR 12 months ago) | Recalculate |
| Bookings | Contracted ARR of won New Business and Expansion deals, by close month. Renewals are excluded | Sum |
| Win rate | Won / (won + lost) deals, New Business only, by close month | Recalculate |

**Rules**
- **Active at month end:** `start_date <= month end` and `end_date > month end`. The end date is the first day the subscription is no longer active, and a renewal starts on that date.
- GRR and NRR are N/A for the first 12 months, or when ARR 12 months ago is zero.
- Movement amounts are stored as positive numbers.
- An account that leaves and returns would be counted as New. The generator creates no such accounts, and a check confirms it.
- Bookings and ARR are different on purpose. Bookings measure what sales closed. ARR measures what is being billed.

### 2.4 Movement Rules

Rules are checked in order. Each account has one movement type per month.

| Order | Condition | Type |
|---|---|---|
| 0 | First month of data | Opening balance |
| 1 | Opening = 0 and closing = 0 | None |
| 2 | Opening = 0 and closing > 0 | New |
| 3 | Opening > 0 and closing = 0 | Churn |
| 4 | Closing > opening | Expansion |
| 5 | Closing < opening | Contraction |
| 6 | Closing = opening | No change |

In the first month, opening ARR is set equal to closing ARR and all movements are zero. The bridge starts in the second month.

### 2.5 Region At The Time, or Current Region

- **At the time** (default): the account's region when the month ended. Past results do not change when an account moves.
- **Current:** today's region applied to all months. Useful for comparing a territory as it looks now.
- After a move, a region's opening ARR will not equal its closing ARR for the previous month, because the account was counted elsewhere. The company total is not affected. The month-to-month check is therefore run at company level and by account, not by region.
- Bookings and win rate always use the account's region when the deal closed, whichever option is selected.

## 3. Schema Design

Catalog: `quote_to_arr`. Schemas: `bronze`, `silver`, `gold`, `ops`. Volume: `quote_to_arr.bronze.landing`.

### 3.1 Bronze

Every source column is a STRING. Each table also has `_source_file` and `_loaded_at`.

| Table | Source columns |
|---|---|
| `crm_accounts_raw` | `account_id`, `account_name`, `segment`, `region`, `owner_id`, `created_date`, `last_modified_at`, `extracted_at`, `snapshot_date` |
| `crm_users_raw` | `user_id`, `user_name`, `role`, `manager_id` |
| `crm_opportunities_raw` | `opportunity_id`, `account_id`, `opportunity_type`, `stage`, `close_date`, `arr_amount` |
| `billing_subscriptions_raw` | `subscription_id`, `account_id`, `opportunity_id`, `start_date`, `end_date`, `mrr_amount` |
| `published_arr_raw` | `month`, `published_arr` |
| `report_usage_raw` | `event_id`, `report_id`, `report_name`, `viewer_id`, `viewed_at` |

### 3.2 Silver

| Table | Grain | Key changes |
|---|---|---|
| `accounts` | One row per account and snapshot | Latest record kept, regions standardized, dates typed |
| `users` | One row per user | Blank manager becomes null |
| `opportunities` | One row per opportunity | Two date formats and text amounts converted. `is_known_account` flag added |
| `subscriptions` | One row per subscription | Typed, MRR as DECIMAL(18,2) |
| `published_arr` | One row per month | Typed |
| `report_usage` | One row per view | Typed |

### 3.3 Gold

| Object | Grain | Columns |
|---|---|---|
| `dim_date` | One row per day, 2024-01-01 to 2026-12-31 | `date_day`, `month_start`, `month_end`, `month_name`, `quarter`, `year` |
| `dim_account` | One row per account version (SCD2) | `account_key`, `account_id`, `account_name`, `segment`, `region`, `owner_id`, `created_date`, `valid_from`, `valid_to`, `is_current` |
| `vw_account_current` | One row per account | The current version of each account |
| `dim_sales_rep` | One row per CRM user | `rep_id`, `rep_name`, `role`, `manager_id`, `hierarchy_level`, `hierarchy_path`, `vp_name`, `manager_name` |
| `fact_arr_monthly` | One row per account and month, from the month the account was created, including zero ARR | `month`, `account_id`, `account_key`, `rep_id`, `opening_arr`, `new_arr`, `expansion_arr`, `contraction_arr`, `churn_arr`, `closing_arr`, `movement_type`, `arr_12m_ago`, `retained_arr_12m` |
| `fact_opportunity` | One row per opportunity | `opportunity_id`, `account_id`, `account_key`, `rep_id`, `close_date`, `close_month`, `opportunity_type`, `stage`, `contracted_arr`, `is_won`, `is_lost` |
| `vw_bookings_monthly` | One row per close month, region and segment | `bookings_arr`, `won_count`, `lost_count` |
| `vw_published_reconciliation` | One row per month | `month`, `calculated_arr`, `published_arr`, `variance`, `check_status` |
| `vw_crm_billing_reconciliation` | One row per won opportunity | `contracted_arr`, `billed_arr`, `variance`, `match_status` |
| `vw_report_usage` | One row per report | `last_viewed_at`, `views_90d`, `viewers_90d`, `usage_status` |
| `vw_my_region_arr` | One row per month and region | Only the regions assigned to the signed-in user |
| `mv_arr_metrics` | Metric view | See Section 3.6 |

### 3.4 Ops

| Object | Grain | Columns |
|---|---|---|
| `app_usage_events` | One row per app view opened | `event_at`, `session_id`, `user_hash`, `app_view`, `action` |
| `user_region_access` | One row per user and region | `user_email`, `region`. Filled at run time, never committed. Kept in `ops` so the app's own identity cannot read the emails |

### 3.5 Design Decisions

| Decision | Reason |
|---|---|
| Track `region`, `segment` and `owner_id` as SCD2. Overwrite `account_name` (Type 1) | Reporting depends on the first three. A name correction should not create a new version |
| `account_key` is `account_id` plus the `valid_from` date | Readable, and identical on every rebuild |
| `valid_to` is exclusive, and `9999-12-31` for current rows | Simple joins with no gaps or overlaps |
| The first version starts on the account's `created_date`. Later versions start on the snapshot date | Every month has a matching version. A snapshot shows that a change happened by that date, not the exact moment |
| `fact_arr_monthly` stores both `account_key` and `account_id` | One join gives the region at the time, the other gives the current region |
| `rep_id` comes from the account version for that month | ARR stays with whoever owned the account then |
| An "Unknown" member exists in `dim_account` | An opportunity with an unknown account still appears |
| The hierarchy starts at the role CRO, not at "manager is blank" | Otherwise a user with a missing manager would look like a second CRO |
| Bookings and win rate use a SQL view, not the metric view | They come from a different fact with a different grain. Ratios are still calculated from summed counts |
| Reconciliation is done per deal | Each won deal should have exactly one subscription, so every variance has one clear cause |

### 3.6 Metric View

- **Source:** `gold.fact_arr_monthly`, joined to `dim_account` on `account_key`, `vw_account_current` on `account_id`, and `dim_sales_rep` on `rep_id`.
- **Dimensions (7):** `month`, `region_at_time`, `region_current`, `segment`, `vp_name`, `manager_name`, `rep_name`.
- **Measures (12):** `total_arr`, `total_opening_arr`, `total_new_arr`, `total_expansion_arr`, `total_contraction_arr`, `total_churn_arr`, `net_new_arr`, `retention_base_arr`, `gross_retained_arr`, `net_retained_arr`, `grr`, `nrr`.
- Balances use a window with `order: month`, `range: current` and `semiadditive: last`, so ARR is never added across months. Opening ARR uses `semiadditive: first`.
- Every measure has a `comment`, which the app shows as its definition.

## 4. Synthetic Data and Planted Issues

All IDs below are fixed, so every planted issue can be tested.

### 4.1 How The Data Is Created

- 200 accounts and 24 months, December 2024 to November 2026.
- One fixed seed. The same files every time.
- 12-month subscriptions that start on the deal's close date. Each won deal creates one subscription, except `OPP-90002`.
- **Renewal:** won renewals replace all of the account's subscriptions from the end date, at the same, higher or lower value. Lost renewals end the account's subscriptions (churn).
- **Expansion:** adds a subscription with the same end date as the main one.
- 28 CRM users: 1 CRO (`USR-001`), 3 VPs (`USR-002` to `004`), 6 managers (`USR-005` to `010`), 18 reps (`USR-011` to `028`).
- VPs, managers and reps are split evenly across East, Central and West. Reps `011` to `016` are East, `017` to `022` Central, `023` to `028` West.
- Two account snapshots: 2024-12-01 (140 accounts) and 2026-07-01 (all 200). Accounts 141 to 200 were created between 2025-01-01 and 2026-06-30. No account disappears.
- The earliest subscriptions start in January 2024, and open deals have an expected close date no later than 2026-12-31, so every date exists in `dim_date`.
- Accounts can exist in the CRM as prospects before they buy. No subscription starts before its account's `created_date`.
- The generator saves a calculation of monthly ARR made in Python, separately from the SQL, for use as expected results.

### 4.2 Planted Issues

| # | Source | Planted issue | Fixed case | Expected handling |
|---|---|---|---|---|
| D1 | Accounts | Exact duplicate rows | 3 in each snapshot | Keep one |
| D2 | Accounts | Older record that arrives later | `ACC-025`, second snapshot: an older `last_modified_at` with a later `extracted_at` | Keep the newest `last_modified_at`, not the last to arrive. The newest record matches the first snapshot, so no new version is created. The older record has a different region, so keeping it would create a false change |
| D3 | Accounts | Inconsistent region names | `EAST`, `E`, extra spaces, and similar | Map to East, Central or West. An unmapped value stops the run |
| D4 | Accounts | Region change, East to Central, with a new owner | `ACC-010`, `ACC-044`, `ACC-118`, all with ARR in June and July 2026 | New version |
| D5 | Accounts | Segment change, SMB to Mid-Market | `ACC-073` | New version |
| D6 | Accounts | Owner change only (same region) | `ACC-105` | New version |
| D7 | Accounts | Name change only | `ACC-090` | Overwrite. No new version |
| D8 | Accounts | `last_modified_at` changed, nothing else did | `ACC-101` | No new version |
| D9 | Users | Missing manager | `USR-024`, a West rep who owns accounts with ARR | Shown as "Unassigned" |
| D10 | Opportunities | Two date formats | `yyyy-MM-dd` and `MM/dd/yyyy` | Convert both |
| D11 | Opportunities | Amounts as text | `$60,000.00` | Convert |
| D12 | Opportunities | Unknown account | `OPP-90001` (open, account `ACC-999`) | Keep, flag, map to Unknown |
| D13 | Opportunities and billing | Won deal never billed | `OPP-90002`, `ACC-160`, New Business, closed 2026-10-05, contracted 60,000. The account has no other ARR | "Not billed" |
| D14 | Opportunities and billing | Billed at the wrong amount | `OPP-90003`, `ACC-131`, New Business, closed 2026-09-01, contracted 48,000, billed 3,600 a month (43,200) | "Amount mismatch", 4,800 |
| D15 | Published ARR | One month does not match | October 2026 is 60,000 too high, because Finance counted `OPP-90002` although it was never billed. November was corrected | Fail for that month |
| D16 | Report usage | Unused reports | 12 reports: 3 Stale, 2 Low, 7 Active | See Section 4.4 |

### 4.3 Expected Results

| Check | Expected |
|---|---|
| `crm_accounts_raw` rows | 347 (140 + 3, and 200 + 3 + 1) |
| `silver.accounts` rows | 340 (140 + 200) |
| New versions created by the second snapshot | 5 (D4 x 3, D5, D6) |
| `dim_account` rows | 206 (200 first versions + 5 new versions + 1 Unknown) |
| `dim_sales_rep` rows by level | Level 1: 1, level 2: 3, level 3: 6, level 4: 17, unassigned: 1. Total 28 |
| Published ARR matches | 23 of 24 months. October 2026 variance +60,000 |
| Won deals that do not match billing | 2 (`OPP-90002`, `OPP-90003`) |
| Subscriptions | Number of won deals minus 1 |
| `dim_date` rows | 1,096 |

ARR totals, movement counts and fact row counts are checked against the expected results saved by the generator.

### 4.4 Report Usage Status

Usage is measured at a fixed reference date of 2026-11-30, so results do not change from day to day.

| Views in the last 90 days | Status |
|---|---|
| 0 | Stale |
| 1 to 9 | Low |
| 10 or more | Active |

Limitation: a usage log cannot show a report that was never opened. That needs a full list of reports.

