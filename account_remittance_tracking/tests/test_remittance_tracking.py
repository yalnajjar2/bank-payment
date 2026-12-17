# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl.html).
from datetime import timedelta

from odoo import fields
from odoo.exceptions import UserError, ValidationError
from odoo.tests import TransactionCase, tagged
from odoo.tests.common import new_test_user


@tagged("post_install", "-at_install")
class TestRemittanceTracking(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.partner = cls.env["res.partner"].create(
            {"name": "Remittance test supplier"}
        )
        cls.journal = cls.env["account.journal"].create(
            {
                "name": "Remittance Test Bank",
                "code": "RMTST",
                "type": "bank",
                "company_id": cls.env.company.id,
            }
        )
        cls.model = cls.env["account.remittance.tracking"]
        cls.approver = new_test_user(
            cls.env,
            login="remittance_checker",
            groups="base.group_user,"
            "account_remittance_tracking.group_remittance_approver",
            company_id=cls.env.company.id,
            company_ids=[(6, 0, [cls.env.company.id])],
        )

    def _create(self, **kwargs):
        return self.model.create(
            {
                "partner_id": self.partner.id,
                "amount": 100,
                "journal_id": self.journal.id,
                **kwargs,
            }
        )

    def _change(self, rec, state):
        rec._request_status(state, "Recorded external evidence", "TEST-EVIDENCE")
        if rec.pending_state:
            rec.with_user(self.approver).action_approve_status()
            rec.invalidate_recordset()

    def test_normal_lifecycle(self):
        rec = self._create(bank_reference="TEST-BANK-001")
        for state in (
            "bank_draft",
            "submitted",
            "processing",
            "bank_executed",
            "awaiting_supplier",
            "confirmed",
        ):
            self._change(rec, state)
        self.assertEqual(rec.state, "confirmed")
        self.assertTrue(rec.last_transition_at)
        self.assertTrue(rec.last_transition_by)
        self.assertEqual(rec.transition_note, "Recorded external evidence")
        with self.assertRaises(UserError):
            rec.unlink()

    def test_hold_and_return(self):
        rec = self._create(bank_reference="TEST-BANK-002")
        for state in (
            "bank_draft",
            "submitted",
            "on_hold",
            "submitted",
            "processing",
            "bank_executed",
            "awaiting_supplier",
            "confirmed",
            "returned",
        ):
            self._change(rec, state)
        self.assertEqual(rec.state, "returned")
        with self.assertRaises(UserError):
            self._change(rec, "draft")

    def test_invalid_changes(self):
        rec = self._create()
        with self.assertRaises(UserError):
            self._change(rec, "confirmed")
        with self.assertRaises(UserError):
            rec.write({"state": "bank_draft"})
        with self.assertRaises(UserError):
            rec.write({"last_transition_by": False})
        with self.assertRaises(UserError):
            self._create(state="confirmed")
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            self._create(amount=-1)
        self._change(rec, "bank_draft")
        with self.assertRaises(UserError):
            rec.write({"amount": 200})

    def test_context_cannot_skip_draft(self):
        rec = self.model.with_context(default_state="confirmed").create(
            {
                "partner_id": self.partner.id,
                "amount": 100,
                "journal_id": self.journal.id,
            }
        )
        self.assertEqual(rec.state, "draft")

    def test_rejection_and_cancellation(self):
        rec = self._create()
        for state in ("bank_draft", "submitted", "rejected"):
            self._change(rec, state)
        self.assertEqual(rec.state, "rejected")
        with self.assertRaises(UserError):
            self._change(rec, "confirmed")
        other = self._create()
        self._change(other, "cancelled")
        self.assertEqual(other.state, "cancelled")

    def test_missing_bank_journal(self):
        rec = self._create(journal_id=False)
        with self.assertRaises(UserError):
            self._change(rec, "bank_draft")

    def test_history_is_created_and_readonly(self):
        rec = self._create()
        self._change(rec, "bank_draft")
        self.assertEqual(len(rec.history_ids), 1)
        self.assertEqual(rec.history_ids.from_state, "draft")
        self.assertEqual(rec.history_ids.to_state, "bank_draft")
        self.assertEqual(rec.history_ids.changed_by, self.env.user)
        with self.assertRaises(UserError):
            rec.history_ids.write({"note": "tampered"})
        with self.assertRaises(UserError):
            rec.history_ids.unlink()
        self._change(rec, "draft")
        with self.assertRaises(UserError):
            rec.unlink()

    def test_bank_execution_needs_evidence(self):
        rec = self._create()
        self._change(rec, "bank_draft")
        self._change(rec, "submitted")
        with self.assertRaises(UserError):
            self._change(rec, "bank_executed")
        rec.bank_reference = "BANK-002"
        with self.assertRaises(UserError):
            rec._request_status("bank_executed", "Missing evidence", False)
        self._change(rec, "bank_executed")
        self.assertEqual(rec.state, "bank_executed")

    def test_cannot_skip_bank_execution(self):
        rec = self._create()
        self._change(rec, "bank_draft")
        self._change(rec, "submitted")
        with self.assertRaises(UserError):
            self._change(rec, "awaiting_supplier")

    def test_hold_cannot_skip_execution(self):
        rec = self._create()
        self._change(rec, "bank_draft")
        self._change(rec, "submitted")
        self._change(rec, "on_hold")
        with self.assertRaises(UserError):
            self._change(rec, "awaiting_supplier")
        self._change(rec, "submitted")
        self.assertEqual(rec.state, "submitted")

    def test_independent_approval(self):
        rec = self._create(bank_reference="BANK-APPROVAL")
        self._change(rec, "bank_draft")
        self._change(rec, "submitted")
        with self.assertRaises(UserError):
            rec.write(
                {
                    "state": "bank_executed",
                    "transition_note": "Direct bypass",
                    "evidence_reference": "TEST",
                }
            )
        rec._request_status("bank_executed", "Bank proof", "TEST")
        self.assertEqual(rec.state, "submitted")
        self.assertEqual(rec.pending_state, "bank_executed")
        with self.assertRaises(UserError):
            rec.action_approve_status()
        with self.assertRaises(UserError):
            rec.write({"bank_reference": "CHANGED"})
        rec.with_user(self.approver).action_approve_status()
        rec.invalidate_recordset()
        self.assertEqual(rec.state, "bank_executed")
        self.assertFalse(rec.pending_state)
        self.assertEqual(rec.history_ids[0].requested_by, self.env.user)
        self.assertEqual(rec.history_ids[0].changed_by, self.approver)

    def test_decline_does_not_change_status(self):
        rec = self._create(bank_reference="BANK-DECLINE")
        self._change(rec, "bank_draft")
        self._change(rec, "submitted")
        rec._request_status("bank_executed", "Bank proof", "TEST")
        rec.with_user(self.approver).action_decline_status()
        rec.invalidate_recordset()
        self.assertEqual(rec.state, "submitted")
        self.assertFalse(rec.pending_state)
        self.assertEqual(rec.history_ids[0].requested_by, self.env.user)
        self.assertEqual(rec.history_ids[0].changed_by, self.approver)

    def test_international_transfer_details(self):
        rec = self._create(
            transfer_method="swift",
            uetr="8e9a236c-997d-41a2-823c-9d70bf2c6040",
            charge_bearer="sha",
            bank_fee=15,
        )
        self.assertEqual(rec.bank_fee, 15)
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            rec.write({"uetr": "invalid"})
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            rec.write({"bank_fee": -1})

    def test_document_is_readonly(self):
        rec = self._create()
        doc = self.env["account.remittance.document"].create(
            {
                "remittance_id": rec.id,
                "name": "Bank proof",
                "file_name": "proof.txt",
                "file_data": "dGVzdA==",
            }
        )
        with self.assertRaises(UserError):
            doc.write({"name": "Changed"})
        with self.assertRaises(UserError):
            doc.unlink()
        with self.assertRaises(UserError):
            rec.unlink()

    def test_followup_age_and_activity(self):
        today = fields.Date.context_today(self.model)
        rec = self._create(followup_date=today - timedelta(days=5))
        self.assertEqual(rec.overdue_days, 5)
        self.assertTrue(rec.followup_overdue)
        activity_type = self.env.ref(
            "account_remittance_tracking.mail_activity_remittance_followup"
        )
        rec._schedule_overdue_activity(activity_type)
        rec._schedule_overdue_activity(activity_type)
        self.assertEqual(
            len(
                rec.activity_ids.filtered(
                    lambda activity: activity.activity_type_id == activity_type
                )
            ),
            1,
        )

    def test_transfer_request_approval_and_tracking(self):
        method = self.journal.outbound_payment_method_line_ids[:1]
        self.assertTrue(method)
        bank = self.env["res.partner.bank"].create(
            {"partner_id": self.partner.id, "acc_number": "TEST-ACCOUNT-01"}
        )
        request = self.env["account.transfer.request"].create(
            {
                "partner_id": self.partner.id,
                "beneficiary_bank_id": bank.id,
                "amount": 100,
                "journal_id": self.journal.id,
                "payment_method_line_id": method.id,
                "purpose": "Supplier settlement",
            }
        )
        with self.assertRaises(UserError):
            request.write({"state": "approved"})
        request.action_submit()
        self.assertEqual(request.beneficiary_bank_snapshot, bank.acc_number)
        with self.assertRaises(UserError):
            request.action_approve()
        request.with_user(self.approver).action_approve()
        request.invalidate_recordset()
        self.assertEqual(request.state, "approved")
        self.assertEqual(request.tracking_id.amount, 100)
        with self.assertRaises(UserError):
            request.tracking_id.write({"amount": 200})
        with self.assertRaises(UserError):
            request.tracking_id._request_status("bank_draft", "Test", False)
        request.action_create_payment()
        payment = request.tracking_id.payment_id
        self.assertEqual(payment.state, "draft")
        self.assertEqual(payment.amount, 100)
        self.assertEqual(payment.partner_bank_id, bank)
        with self.assertRaises(UserError):
            payment.write({"amount": 200})
        with self.assertRaises(UserError):
            payment.unlink()
        request.action_create_payment()
        self.assertEqual(request.tracking_id.payment_id, payment)
        request.tracking_id._request_status("bank_draft", "Test", False)
        self.assertEqual(request.remittance_state, "bank_draft")

    def test_ordinary_request_provider_required(self):
        method = self.journal.outbound_payment_method_line_ids[:1]
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            self.env["account.transfer.request"].create(
                {
                    "channel": "ordinary",
                    "partner_id": self.partner.id,
                    "amount": 100,
                    "journal_id": self.journal.id,
                    "payment_method_line_id": method.id,
                    "purpose": "Exchange house transfer",
                }
            )

    def test_ordinary_transfer_request(self):
        method = self.journal.outbound_payment_method_line_ids[:1]
        request = self.env["account.transfer.request"].create(
            {
                "channel": "ordinary",
                "provider_name": "Exchange house",
                "partner_id": self.partner.id,
                "amount": 100,
                "journal_id": self.journal.id,
                "payment_method_line_id": method.id,
                "purpose": "Ordinary transfer",
            }
        )
        request.action_submit()
        request.with_user(self.approver).action_approve()
        request.invalidate_recordset()
        self.assertEqual(request.tracking_id.channel, "ordinary")
        self.assertEqual(request.tracking_id.provider_name, "Exchange house")
        request.action_create_payment()
        self.assertEqual(request.payment_id.state, "draft")

    def test_financial_closure_requires_accounting(self):
        rec = self._create(bank_reference="BANK-CLOSURE")
        for state in (
            "bank_draft",
            "submitted",
            "bank_executed",
            "awaiting_supplier",
            "confirmed",
        ):
            self._change(rec, state)
        self.assertEqual(rec.financial_state, "pending")
        with self.assertRaises(UserError):
            rec.action_financial_review()
        with self.assertRaises(UserError):
            rec.write({"accounting_reviewed_by": self.env.uid})

    def test_financial_review_cannot_be_injected_on_create(self):
        rec = self._create(
            accounting_reviewed_by=self.env.uid,
            accounting_review_note="Forged",
        )
        self.assertFalse(rec.accounting_reviewed_by)
        self.assertFalse(rec.accounting_review_note)

    def test_bank_request_requires_beneficiary_account(self):
        request = self.env["account.transfer.request"].create(
            {
                "partner_id": self.partner.id,
                "amount": 100,
                "journal_id": self.journal.id,
                "payment_method_line_id": (
                    self.journal.outbound_payment_method_line_ids[:1].id
                ),
                "purpose": "Bank transfer",
            }
        )
        with self.assertRaises(UserError):
            request.action_submit()

    def test_exception_cannot_be_resolved_without_reversal(self):
        rec = self._create()
        self._change(rec, "cancelled")
        self.assertEqual(rec.financial_state, "exception")
        with self.assertRaises(UserError):
            rec._complete_exception_review("Review", self.env["account.move"])
        with self.assertRaises(UserError):
            rec.write({"exception_resolution_move_id": False})

    def test_beneficiary_account_change_blocks_approval(self):
        bank = self.env["res.partner.bank"].create(
            {"partner_id": self.partner.id, "acc_number": "TEST-ACCOUNT-02"}
        )
        request = self.env["account.transfer.request"].create(
            {
                "partner_id": self.partner.id,
                "beneficiary_bank_id": bank.id,
                "amount": 100,
                "journal_id": self.journal.id,
                "payment_method_line_id": (
                    self.journal.outbound_payment_method_line_ids[:1].id
                ),
                "purpose": "Bank transfer",
            }
        )
        request.action_submit()
        bank.acc_number = "TEST-ACCOUNT-03"
        with self.assertRaises(UserError):
            request.with_user(self.approver).action_approve()

    def test_rejected_request_replacement_keeps_original(self):
        request = self.env["account.transfer.request"].create(
            {
                "channel": "ordinary",
                "provider_name": "Exchange house",
                "partner_id": self.partner.id,
                "amount": 100,
                "journal_id": self.journal.id,
                "payment_method_line_id": (
                    self.journal.outbound_payment_method_line_ids[:1].id
                ),
                "purpose": "Transfer",
            }
        )
        request.action_submit()
        request.with_user(self.approver).action_reject()
        request.invalidate_recordset()
        revision = request.browse(request.action_create_revision()["res_id"])
        self.assertEqual(request.state, "rejected")
        self.assertEqual(revision.state, "draft")
        self.assertEqual(revision.previous_request_id, request)
        self.assertEqual(request.action_create_revision()["res_id"], revision.id)
        self.assertFalse(revision.tracking_id)

    def test_cancelled_approved_request_without_payment_can_close(self):
        request = self.env["account.transfer.request"].create(
            {
                "channel": "ordinary",
                "provider_name": "Exchange house",
                "partner_id": self.partner.id,
                "amount": 100,
                "journal_id": self.journal.id,
                "payment_method_line_id": (
                    self.journal.outbound_payment_method_line_ids[:1].id
                ),
                "purpose": "Transfer",
            }
        )
        request.action_submit()
        request.with_user(self.approver).action_approve()
        request.invalidate_recordset()
        rec = request.tracking_id
        self._change(rec, "cancelled")
        rec._complete_exception_review("No payment created", self.env["account.move"])
        self.assertEqual(rec.financial_state, "exception_resolved")
        self.assertTrue(rec.no_posting_reviewed)
        with self.assertRaises(UserError):
            request.action_create_payment()

    def test_partial_return_requires_independent_review(self):
        rec = self._create(bank_reference="PARTIAL-01")
        for state in ("bank_draft", "submitted", "bank_executed"):
            self._change(rec, state)
        model = self.env["account.remittance.partial.return"]
        partial = model.create(
            {
                "remittance_id": rec.id,
                "amount": 30,
                "reference": "RETURN-30",
                "note": "External credit evidence",
            }
        )
        with self.assertRaises(UserError):
            partial.action_approve()
        partial.with_user(self.approver).action_approve()
        rec.invalidate_recordset()
        self.assertEqual(rec.partial_return_amount, 30)
        self.assertEqual(rec.remaining_transfer_amount, 70)
        self.assertEqual(rec.financial_state, "partial_return")
        with self.assertRaises(UserError):
            partial.write({"amount": 50})
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            model.create(
                {
                    "remittance_id": rec.id,
                    "amount": 70,
                    "reference": "RETURN-70",
                    "note": "Would exhaust original amount",
                }
            )

    def test_control_center_drilldown_respects_company(self):
        rec = self._create()
        dashboard = self.env["account.remittance.control.center"].create({})
        self.assertGreaterEqual(dashboard.open_count, 1)
        action = dashboard.with_context(remittance_metric="open").action_open_metric()
        self.assertIn(rec, self.model.search(action["domain"]))
        self.assertIn(("company_id", "=", rec.company_id.id), action["domain"])

    def test_partial_return_financial_review_rejects_missing_payment(self):
        rec = self._create(bank_reference="PARTIAL-02")
        for state in ("bank_draft", "submitted", "bank_executed"):
            self._change(rec, state)
        partial = self.env["account.remittance.partial.return"].create(
            {
                "remittance_id": rec.id,
                "amount": 25,
                "reference": "RETURN-25",
                "note": "External evidence",
            }
        )
        partial.with_user(self.approver).action_approve()
        with self.assertRaises(UserError):
            partial._complete_refund_review(self.env["account.payment"], "Review")

    def test_register_milestones_are_derived_from_history(self):
        rec = self._create(bank_reference="TIMELINE-01")
        for state in ("bank_draft", "submitted", "bank_executed"):
            self._change(rec, state)
        self.assertTrue(rec.submitted_to_provider_at)
        self.assertTrue(rec.executed_at)
        self.assertFalse(rec.supplier_confirmed_at)
        with self.assertRaises(UserError):
            rec.write({"executed_at": fields.Datetime.now()})
        for state in ("awaiting_supplier", "confirmed"):
            self._change(rec, state)
        self.assertTrue(rec.supplier_confirmed_at)

    def test_ordinary_provider_reference_supports_execution(self):
        rec = self._create(
            channel="ordinary",
            provider_name="Exchange house",
            ordinary_network="Local network",
            provider_transaction_reference="ORD-001",
        )
        for state in ("bank_draft", "submitted", "bank_executed"):
            self._change(rec, state)
        self.assertTrue(rec.executed_at)
        self.assertEqual(rec.provider_transaction_reference, "ORD-001")

    def test_followup_log_preserves_contact_history(self):
        rec = self._create()
        entry = self.env["account.remittance.followup"].create(
            {
                "remittance_id": rec.id,
                "contacted_party": "provider",
                "contact_method": "phone",
                "note": "Provider requested more time",
            }
        )
        self.assertTrue(rec.last_contact_at)
        self.assertEqual(rec.followup_log_ids, entry)
        self.assertEqual(rec.state, "draft")
        with self.assertRaises(UserError):
            entry.write({"note": "Changed"})
        with self.assertRaises(UserError):
            entry.unlink()

    def test_followup_log_reschedules_main_deadline(self):
        today = fields.Date.context_today(self.model)
        rec = self._create(followup_date=today - timedelta(days=1))
        activity_type = self.env.ref(
            "account_remittance_tracking.mail_activity_remittance_followup"
        )
        rec._schedule_overdue_activity(activity_type)
        next_date = today + timedelta(days=3)
        self.env["account.remittance.followup"].create(
            {
                "remittance_id": rec.id,
                "note": "Provider promised an update",
                "next_contact_date": next_date,
            }
        )
        self.assertEqual(rec.followup_date, next_date)
        self.assertEqual(rec.followup_log_count, 1)
        self.assertEqual(
            rec.activity_ids.filtered(
                lambda activity: activity.activity_type_id == activity_type
            ).date_deadline,
            next_date,
        )

    def test_followup_due_today_creates_activity(self):
        rec = self._create(followup_date=fields.Date.context_today(self.model))
        activity_type = self.env.ref(
            "account_remittance_tracking.mail_activity_remittance_followup"
        )
        rec._schedule_overdue_activity(activity_type)
        self.assertTrue(
            rec.activity_ids.filtered(
                lambda activity: activity.activity_type_id == activity_type
            )
        )

    def test_control_center_channel_and_deadline_metrics(self):
        today = fields.Date.context_today(self.model)
        bank = self._create(followup_date=today)
        ordinary = self._create(
            channel="ordinary",
            provider_name="Exchange house",
        )
        dashboard = self.env["account.remittance.control.center"].create({})
        for metric, record in (
            ("bank_open", bank),
            ("ordinary_open", ordinary),
            ("today", bank),
            ("unscheduled", ordinary),
        ):
            action = dashboard.with_context(
                remittance_metric=metric
            ).action_open_metric()
            self.assertIn(record, self.model.search(action["domain"]))

    def test_register_report_filters_by_channel_and_currency(self):
        bank = self._create()
        ordinary = self._create(channel="ordinary", provider_name="Exchange house")
        wizard = self.env["account.remittance.register.report"].create(
            {"channel": "bank", "currency_id": bank.currency_id.id}
        )
        records = wizard._report_records()
        self.assertIn(bank, records)
        self.assertNotIn(ordinary, records)
        self.assertTrue(all(rec.currency_id == bank.currency_id for rec in records))

    def test_provider_report_pending_receipts_and_duration_samples(self):
        rec = self._create(bank_reference="SUMMARY-01")
        for state in ("bank_draft", "submitted", "bank_executed"):
            self._change(rec, state)
        wizard = self.env["account.remittance.register.report"].create(
            {"currency_id": rec.currency_id.id, "pending_receipt_only": True}
        )
        self.assertIn(rec, wizard._report_records())
        summary = wizard._provider_summary(rec)[0]
        self.assertEqual(summary["pending_count"], 1)
        self.assertEqual(summary["pending_amount"], 100)
        self.assertEqual(summary["execution_hours_count"], 1)
        self.assertIsNone(summary["receipt_hours"])
        for state in ("awaiting_supplier", "confirmed"):
            self._change(rec, state)
        self.assertNotIn(rec, wizard._report_records())
        summary = wizard._provider_summary(rec)[0]
        self.assertEqual(summary["pending_amount"], 0)
        self.assertEqual(summary["receipt_hours_count"], 1)

    def test_overdue_escalation_does_not_duplicate_activity(self):
        rec = self._create(
            followup_date=fields.Date.context_today(self.model) - timedelta(days=3),
            escalation_officer_id=self.approver.id,
        )
        activity_type = self.env.ref(
            "account_remittance_tracking.mail_activity_remittance_escalation"
        )
        with self.assertRaises(UserError):
            rec.action_escalate_overdue()
        rec.with_user(self.approver).action_escalate_overdue()
        rec.with_user(self.approver).action_escalate_overdue()
        rec.invalidate_recordset()
        activities = rec.activity_ids.filtered(
            lambda activity: activity.activity_type_id == activity_type
        )
        self.assertEqual(len(activities), 1)
        self.assertEqual(activities.user_id, self.approver)
        self.assertEqual(rec.state, "draft")

    def test_escalation_requires_overdue_threshold(self):
        rec = self._create(
            followup_date=fields.Date.context_today(self.model) - timedelta(days=2),
            escalation_officer_id=self.approver.id,
        )
        with self.assertRaises(UserError):
            rec.with_user(self.approver).action_escalate_overdue()

    def test_transfer_app_menu_links_existing_request_actions(self):
        root = self.env.ref("account_remittance_tracking.menu_remittance_app")
        for menu_id, action_id in (
            ("app_bank_requests", "action_bank_transfer_request"),
            ("app_ordinary_requests", "action_ordinary_transfer_request"),
        ):
            menu = self.env.ref("account_remittance_tracking." + menu_id)
            action = self.env.ref("account_remittance_tracking." + action_id)
            self.assertEqual(menu.parent_id, root)
            self.assertEqual(menu.action, action)
            self.assertEqual(action.res_model, "account.transfer.request")
        self.assertFalse(root.parent_id)
        self.assertTrue(
            self.env["ir.module.module"]
            .search([("name", "=", "account_remittance_tracking")], limit=1)
            .application
        )
