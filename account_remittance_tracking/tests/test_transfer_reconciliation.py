# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl.html).
from odoo.exceptions import UserError
from odoo.tests import tagged
from odoo.tests.common import new_test_user

from odoo.addons.account.tests.common import AccountTestInvoicingCommon


@tagged("post_install", "-at_install")
class TestTransferReconciliation(AccountTestInvoicingCommon):
    def test_bank_request_closes_only_after_native_reconciliation(self):
        journal = self.company_data["default_journal_bank"]
        supplier = self.partner_a
        bank_model = self.env["res.partner.bank"].sudo()
        bank = bank_model.create(
            {
                "acc_number": "RMT-CLOSE-001",
                "partner_id": supplier.id,
            }
        )
        maker = new_test_user(
            self.env(su=True),
            login="transfer_reconciliation_maker",
            groups="base.group_user,account.group_account_manager,"
            "account_payment_order.group_account_payment",
            company_id=self.env.company.id,
            company_ids=[(6, 0, [self.env.company.id])],
        )
        checker = new_test_user(
            self.env(su=True),
            login="transfer_reconciliation_checker",
            groups="base.group_user,"
            "account_remittance_tracking.group_remittance_approver",
            company_id=self.env.company.id,
            company_ids=[(6, 0, [self.env.company.id])],
        )
        bill = self.init_invoice(
            "in_invoice", partner=supplier, amounts=[100], taxes=[], post=True
        )
        requests = self.env["account.transfer.request"].with_user(maker)
        request = requests.create(
            {
                "channel": "bank",
                "partner_id": supplier.id,
                "beneficiary_bank_id": bank.id,
                "amount": bill.amount_total,
                "currency_id": bill.currency_id.id,
                "journal_id": journal.id,
                "payment_method_line_id": self.outbound_payment_method_line.id,
                "purpose": "Pay posted supplier bill",
            }
        )
        request.action_submit()
        request.with_user(checker).action_approve()
        request.action_create_payment()
        remittance = request.tracking_id
        remittance.invoice_ids = bill
        remittance.bank_reference = "RMT-BANK-EVIDENCE"
        for status in (
            "bank_draft",
            "submitted",
            "bank_executed",
            "awaiting_supplier",
            "confirmed",
        ):
            remittance._request_status(status, "Recorded evidence", "REF-EVIDENCE")
            if remittance.pending_state:
                remittance.with_user(checker).action_approve_status()
        payment = request.payment_id
        self.assertEqual(remittance.financial_state, "pending")
        with self.assertRaises(UserError):
            remittance._complete_financial_review("Premature")

        bank.acc_number = "RMT-CLOSE-CHANGED"
        with self.assertRaisesRegex(UserError, "approved beneficiary bank account"):
            payment.action_post()
        bank.acc_number = "RMT-CLOSE-001"
        bank.allow_out_payment = True
        payment.action_post()
        self.assertEqual(payment.move_id.state, "posted")
        liquidity, counterpart, _writeoffs = payment._seek_for_lines()
        bill_payable = bill.with_user(maker).line_ids.filtered(
            lambda line: line.account_type == "liability_payable"
        )
        (counterpart | bill_payable).reconcile()
        self.assertEqual(remittance.financial_state, "pending")

        # Importing the statement is a separate accounting operation.
        statement_model = self.env["account.bank.statement.line"].sudo()
        statement = statement_model.create(
            {
                "payment_ref": "RMT-BANK-EVIDENCE",
                "journal_id": journal.id,
                "partner_id": supplier.id,
                "amount": -bill.amount_total,
            }
        )
        _liquidity, suspense, _other = statement.with_context(
            skip_account_move_synchronization=True
        )._seek_for_lines()
        suspense.account_id = liquidity.account_id
        (suspense | liquidity.sudo()).reconcile()

        self.assertIn(statement, payment.reconciled_statement_line_ids)
        self.assertIn(bill, payment.reconciled_bill_ids)
        self.assertEqual(remittance.financial_state, "ready")
        remittance._complete_financial_review("REVIEW-CLOSE-001")
        self.assertEqual(remittance.financial_state, "closed")
        self.assertEqual(remittance.accounting_reviewed_by, maker)

        remittance._request_status("returned", "Transfer returned", "REF-RETURN")
        remittance.with_user(checker).action_approve_status()
        self.assertEqual(remittance.financial_state, "exception")
        reversal = payment.move_id._reverse_moves()
        with self.assertRaises(UserError):
            remittance._complete_exception_review("Draft reversal", reversal)
        reversal.action_post()
        remittance._complete_exception_review("REVIEW-RETURN-001", reversal)
        self.assertEqual(remittance.financial_state, "exception_resolved")
        self.assertEqual(remittance.exception_resolution_move_id, reversal)
