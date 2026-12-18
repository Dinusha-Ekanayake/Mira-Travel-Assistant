# Worked quotes (hand calculations)

These calculations are done by hand from the workbook, independently of the pricing code.
Use them to check the code, and to work out a new expected value during the live demo
when a reviewer changes a pricing setting.

Settings (workbook `Settings` tab): FX 300 LKR per USD, day-tour margin 30%,
multi-day margin 25%, multi-day deposit 25% (rounded up to whole USD),
full payment if the start is within 30 days, round the total up to the next USD 5.
Booking date ("today") is 19 November 2026.

Formula: `price = roundUp5( (cost_LKR / FX) / (1 - margin) )`.

## S02 / Q-1041: Sigiriya and Minneriya Day Tour (T01), 2 adults, 10 Jan 2027

| Line | Workbook cell | Calculation | LKR |
|---|---|---|---:|
| Guide | `Tours!F2` | 9,000 × 1 day | 9,000 |
| Vehicle (car, 2 travellers) | `Transport!D2` | 18,000 × 1 day | 18,000 |
| Entrance | `Tours!G2` | 16,500 × 2 adults | 33,000 |
| Meals | `Tours!I2` | 3,000 × 2 adults × 1 day | 6,000 |
| **Cost** | | | **66,000** |

- Cost in USD: 66,000 ÷ 300 = **220.00**
- Price: 220 ÷ (1 − 0.30) = 314.29 → round up to next 5 → **USD 315**
- Deposit: day tour, pay in full → **USD 315**
- Gross profit: (315 − 220) ÷ 315 = **30.16%**

Change examples:
- Day margin 25%: 220 ÷ 0.75 = 293.33 → **USD 295**, deposit 295.
- Rounding step USD 10 (margin 30%): 314.29 → **USD 320**.
- FX 320: 66,000 ÷ 320 = 206.25; ÷ 0.70 = 294.64 → **USD 295**.

## Q-1042: Cultural Triangle Sri Lanka Package (T09), 2 adults, 3 May 2027

Nights are 3–8 May 2027 (Shoulder season). Hotel order on `Tours!J10`: H12, H12, H02, H02, H03, H03.

| Line | Workbook cell | Calculation | LKR |
|---|---|---|---:|
| Guide | `Tours!F10` | 9,500 × 7 days | 66,500 |
| Vehicle (car) | `Transport!D2` | 18,000 × 7 days | 126,000 |
| Entrance | `Tours!G10` | 38,000 × 2 adults | 76,000 |
| Meals | `Tours!I10` | 4,500 × 2 adults × 7 days | 63,000 |
| Nights 1–2, Anuradhapura Heritage Lodge | `Hotels!F50` | 20,000 × 1 double × 2 nights | 40,000 |
| Nights 3–4, Sigiriya Village | `Hotels!F10` (text "LKR 28,000") | 28,000 × 1 double × 2 nights | 56,000 |
| Nights 5–6, Hotel Suisse | `Hotels!F14` | 25,000 × 1 double × 2 nights | 50,000 |
| **Cost** | | | **477,500** |

- Cost in USD: 477,500 ÷ 300 = **1,591.67**
- Price: 1,591.67 ÷ 0.75 = 2,122.22 → **USD 2,125**
- Deposit: starts more than 30 days away → 25% × 2,125 = 531.25 → **USD 532**
- Gross profit: (2,125 − 1,591.67) ÷ 2,125 = **25.10%**

Change examples:
- Multi-day margin 30%: 1,591.67 ÷ 0.70 = 2,273.81 → **USD 2,275**, deposit 568.75 → **569**.
- Deposit rate 30%: price stays 2,125; deposit 637.50 → **USD 638**.

## S03 / corrected Q-1043: Cultural Triangle (T09), 2 adults + children aged 7 and 10, 12 Apr 2027

Nights 12–17 April 2027 (Shoulder). Children aged 2–11 get child entrance, half meals and an
extra bed every night. Four travellers → van.

| Line | Workbook cell | Calculation | LKR |
|---|---|---|---:|
| Guide | `Tours!F10` | 9,500 × 7 | 66,500 |
| Vehicle (van, 4 travellers) | `Transport!D3` | 26,000 × 7 | 182,000 |
| Entrance | `Tours!G10`, `Tours!H10` | 38,000 × 2 + 19,000 × 2 | 114,000 |
| Meals | `Tours!I10` | 4,500 × 2 × 7 + 2,250 × 2 × 7 | 94,500 |
| Anuradhapura Heritage Lodge | `Hotels!F50`, `Hotels!H50` | (20,000 + 4,500 × 2) × 2 nights | 58,000 |
| Sigiriya Village | `Hotels!F10`, `Hotels!H10` | (28,000 + 6,000 × 2) × 2 nights | 80,000 |
| Hotel Suisse | `Hotels!F14`, `Hotels!H14` | (25,000 + 5,500 × 2) × 2 nights | 72,000 |
| **Cost** | | | **667,000** |

- Cost in USD: 667,000 ÷ 300 = **2,223.33**
- Price: 2,223.33 ÷ 0.75 = 2,964.44 → **USD 2,965**; deposit 741.25 → **USD 742**
- The emailed quote Q-1043 (USD 2,680) leaves out the LKR 64,000 of extra beds.

## Where these numbers are checked

| Values | Test |
|---|---|
| The three quotes above (price, deposit and cost in LKR) | `backend/tests/unit/test_pricing_golden.py::test_golden_quotes` |
| The change examples (day margin 25%, rounding step 10, FX 320, multi-day margin 30%, deposit 30%) | `backend/tests/unit/test_pricing_overrides.py` |
| S02 under the example override file (USD 295) | `backend/tests/unit/test_eval_cases_file.py` and the `DEMO-DAY-MARGIN-25` evaluation case |

To check a new setting change, work out the expected value by hand as above, then add a
row with the override and that value to the parametrised test in
`test_pricing_overrides.py`. To run the S02 conversation through the agent under the
example override file,
[`config/pricing_overrides.example.yaml`](../config/pricing_overrides.example.yaml), see
[testing.md](testing.md#live-pricing-rule-demo).
