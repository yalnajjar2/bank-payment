# Arabic localization coverage

Counts are nonempty translations against the current source templates, not linguistic or
runtime certification. All listed source entries are populated (including intentionally
unchanged technical identifiers). Legal SEPA, templates, and runtime rendering still
require review.

| Module                               | Translated | Total |
| ------------------------------------ | ---------: | ----: |
| account_banking_mandate              |        103 |   103 |
| account_banking_mandate_contact      |          5 |     5 |
| account_banking_mandate_sale         |          7 |     7 |
| account_banking_pain_base            |        184 |   184 |
| account_banking_sepa_credit_transfer |         17 |    17 |
| account_banking_sepa_direct_debit    |         81 |    81 |
| account_payment_mode                 |         75 |    75 |
| account_payment_order                |        212 |   212 |
| account_payment_order_grouped_output |         16 |    16 |
| account_payment_order_notification   |         47 |    47 |
| account_payment_purchase             |         10 |    10 |
| account_payment_purchase_stock       |          3 |     3 |
| account_payment_sale                 |          6 |     6 |
| account_remittance_tracking          |         95 |    95 |

Static review: 861 nonempty entries across 14 Arabic catalogs; no duplicate msgids or
mismatched printf-style placeholders found by the script-based review. Not a substitute
for gettext or Odoo import checks.
