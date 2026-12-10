# Acceptance and deployment gate — Odoo 19 Enterprise

Developer: Yahya alnajjar

Email: y.alnajjar@outlook.sa

Created by: yahya alnajjar

Do not merge or deploy to production until all gates pass.

| Gate              | Evidence required                                                                             |
| ----------------- | --------------------------------------------------------------------------------------------- |
| CI                | Static checks, pre-commit, Odoo and OCB tests green                                           |
| Install           | Fresh installation of all required addons on staging                                          |
| Upgrade           | Backup and upgrade an anonymized copy of the existing database                                |
| Bank transfer     | Draft, maker/checker, payment, execution, receipt, reconciliation, closure                    |
| Ordinary transfer | Provider reference, follow-up, receipt, partial/full returns                                  |
| Reporting         | One currency per report, known totals, sample counts, Arabic PDF rendering                    |
| Security          | Cross-company denial, maker cannot approve, readonly cannot mutate, escalation officer access |
| Scheduling        | Enable follow-up and escalation in staging only; verify deduplication and assignments         |
| UX                | Arabic RTL, mobile and desktop layouts, search, filters, exports                              |
| Rollback          | Restore database and matching prior code version                                              |

Record the tested commit, database snapshot, user roles, expected and actual outcomes,
screenshots where useful, and sign-off by the finance and technical owners. No gate is
deemed passed simply because this checklist exists.
