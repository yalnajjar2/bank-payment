# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl.html).
import base64
import binascii
import uuid
from collections import defaultdict

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

CLOSED_STATES = {"confirmed", "rejected", "cancelled", "returned"}


class AccountRemittanceTracking(models.Model):
    _inherit = "account.remittance.tracking"

    transfer_method = fields.Selection(
        [
            ("local", "Local Bank Transfer"),
            ("swift", "SWIFT Transfer"),
            ("other", "Other Transfer Method"),
        ],
        default="local",
        required=True,
        tracking=True,
    )
    swift_reference = fields.Char(string="SWIFT Reference", copy=False, index=True)
    uetr = fields.Char(string="UETR", copy=False, index=True)
    charge_bearer = fields.Selection(
        [
            ("our", "OUR - Sender Pays"),
            ("sha", "SHA - Shared Charges"),
            ("ben", "BEN - Beneficiary Pays"),
        ],
    )
    fee_currency_id = fields.Many2one(
        "res.currency",
        default=lambda self: self.env.company.currency_id,
    )
    bank_fee = fields.Monetary(currency_field="fee_currency_id", tracking=True)
    invoice_ids = fields.Many2many(
        "account.move",
        string="Supplier Bills",
        check_company=True,
        domain="[('move_type', '=', 'in_invoice'), ('state', '=', 'posted'), "
        "('company_id', '=', company_id)]",
        copy=False,
    )
    document_ids = fields.One2many(
        "account.remittance.document",
        "remittance_id",
        string="Supporting Documents",
        copy=False,
    )

    bank_matched = fields.Boolean(related="payment_id.is_matched")
    payment_reconciled = fields.Boolean(related="payment_id.is_reconciled")
    accounting_reviewed_by = fields.Many2one("res.users", readonly=True, copy=False)
    accounting_reviewed_at = fields.Datetime(readonly=True, copy=False)
    accounting_review_note = fields.Text(readonly=True, copy=False)
    no_posting_reviewed = fields.Boolean(readonly=True, copy=False)
    exception_resolution_move_id = fields.Many2one(
        "account.move",
        readonly=True,
        copy=False,
        check_company=True,
        ondelete="restrict",
    )
    financial_state = fields.Selection(
        [
            ("open", "Operationally Open"),
            ("exception", "Accounting Exception"),
            ("exception_resolved", "Accounting Exception Resolved"),
            ("pending", "Pending Accounting Checks"),
            ("ready", "Ready for Financial Review"),
            ("closed", "Financially Closed"),
        ],
        compute="_compute_financial_state",
    )

    @api.depends(
        "state",
        "payment_id.state",
        "payment_id.move_id.state",
        "payment_id.is_matched",
        "payment_id.is_reconciled",
        "payment_id.reconciled_statement_line_ids",
        "payment_id.reconciled_bill_ids",
        "invoice_ids",
        "accounting_reviewed_by",
        "no_posting_reviewed",
        "exception_resolution_move_id.state",
        "history_ids.to_state",
        "history_ids.from_state",
        "transfer_request_ids",
        "exception_resolution_move_id.reversed_entry_id",
        "exception_resolution_move_id.line_ids.balance",
        "exception_resolution_move_id.line_ids.amount_currency",
        "payment_id.move_id.line_ids.balance",
        "payment_id.move_id.line_ids.amount_currency",
        "channel",
    )
    def _compute_financial_state(self):
        for rec in self:
            if rec.state in {"rejected", "cancelled", "returned"}:
                rec.financial_state = (
                    "exception_resolved"
                    if rec._exception_checks_pass()
                    else "exception"
                )
            elif rec.state != "confirmed":
                rec.financial_state = "open"
            elif not rec._financial_checks_pass():
                rec.financial_state = "pending"
            else:
                rec.financial_state = (
                    "closed" if rec.accounting_reviewed_by else "ready"
                )

    def _financial_checks_pass(self):
        self.ensure_one()
        payment = self.payment_id
        if not payment or payment.move_id.state != "posted":
            return False
        if payment.state not in {"in_process", "paid"}:
            return False
        if payment.journal_id.type == "bank" and not (
            payment.is_matched and payment.reconciled_statement_line_ids
        ):
            return False
        if self.invoice_ids and (
            not payment.is_reconciled or self.invoice_ids - payment.reconciled_bill_ids
        ):
            return False
        return True

    def _exception_checks_pass(self):
        self.ensure_one()
        if not self.accounting_reviewed_by:
            return False
        if self.no_posting_reviewed:
            return self._can_resolve_unposted_exception()
        return self._valid_exception_reversal(self.exception_resolution_move_id)

    def _can_resolve_unposted_exception(self):
        self.ensure_one()
        payment = self.payment_id
        executed = {"bank_executed", "confirmed", "awaiting_supplier"}
        return bool(
            self.state in {"cancelled", "rejected"}
            and self.transfer_request_ids
            and not self.history_ids.filtered(
                lambda h: h.from_state in executed or h.to_state in executed
            )
            and (not payment or (payment.state == "canceled" and not payment.move_id))
        )

    def _valid_exception_reversal(self, reversal):
        self.ensure_one()
        original = self.payment_id.move_id
        if not (
            original
            and reversal
            and original.state == "posted"
            and reversal.state == "posted"
            and reversal.company_id == self.company_id
            and reversal.reversed_entry_id == original
            and reversal.currency_id == original.currency_id
        ):
            return False
        # Check the actual accounting lines, not the net total of a journal entry.
        balances = defaultdict(float)
        amounts = defaultdict(float)
        for line in original.line_ids | reversal.line_ids:
            key = (line.account_id, line.partner_id, line.currency_id)
            balances[key] += line.balance
            amounts[key] += line.amount_currency
        return all(
            self.company_id.currency_id.is_zero(balances[key])
            and (key[2] or self.company_id.currency_id).is_zero(amounts[key])
            for key in balances
        )

    def action_exception_review(self):
        self.ensure_one()
        self._lock_remittance()
        if not self.env.user.has_group("account.group_account_manager"):
            raise UserError(self.env._("Accounting manager permission required."))
        if self.state not in {"returned", "rejected", "cancelled"}:
            raise UserError(self.env._("Only an accounting exception can be resolved."))
        if self.pending_state or self._exception_checks_pass():
            raise UserError(self.env._("Resolve the pending approval before editing."))
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Resolve Accounting Exception"),
            "res_model": "account.remittance.financial.review",
            "view_mode": "form",
            "target": "new",
            "context": {"default_remittance_id": self.id},
        }

    def _complete_exception_review(self, note, reversal):
        self.ensure_one()
        self.action_exception_review()
        if not (note or "").strip():
            raise UserError(self.env._("Enter the financial review reference."))
        reversal.check_access("read")
        unposted = not reversal and self._can_resolve_unposted_exception()
        if not unposted and not self._valid_exception_reversal(reversal):
            raise UserError(
                self.env._("Select a posted full reversal of the original payment.")
            )
        return super().write(
            {
                "accounting_reviewed_by": self.env.uid,
                "accounting_reviewed_at": fields.Datetime.now(),
                "accounting_review_note": note.strip(),
                "exception_resolution_move_id": reversal.id,
                "no_posting_reviewed": unposted,
            }
        )

    def action_financial_review(self):
        self.ensure_one()
        self._lock_remittance()
        if not self.env.user.has_group("account.group_account_manager"):
            raise UserError(self.env._("Accounting manager permission required."))
        if self.state != "confirmed" or not self._financial_checks_pass():
            raise UserError(
                self.env._("Complete the accounting checks before closure.")
            )
        if self.pending_state:
            raise UserError(self.env._("Resolve the pending approval before editing."))
        if self.accounting_reviewed_by:
            raise UserError(self.env._("Financial review is already recorded."))
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Financial Closure"),
            "res_model": "account.remittance.financial.review",
            "view_mode": "form",
            "target": "new",
            "context": {"default_remittance_id": self.id},
        }

    def _complete_financial_review(self, note):
        self.ensure_one()
        self.action_financial_review()
        note = (note or "").strip()
        if not note:
            raise UserError(self.env._("Enter the financial review reference."))
        return super().write(
            {
                "accounting_reviewed_by": self.env.uid,
                "accounting_reviewed_at": fields.Datetime.now(),
                "accounting_review_note": note,
            }
        )

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            vals.update(
                accounting_reviewed_by=False,
                accounting_reviewed_at=False,
                accounting_review_note=False,
                exception_resolution_move_id=False,
                no_posting_reviewed=False,
            )
        return super().create(vals_list)

    @api.constrains("uetr", "transfer_method", "bank_fee", "fee_currency_id")
    def _check_transfer_details(self):
        for rec in self:
            if rec.bank_fee < 0 or (rec.bank_fee and not rec.fee_currency_id):
                raise ValidationError(
                    self.env._("Enter non-negative bank fees with a fee currency.")
                )
            if rec.uetr:
                try:
                    parsed = uuid.UUID(rec.uetr)
                except (ValueError, AttributeError) as error:
                    raise ValidationError(
                        self.env._("UETR must be a canonical version 4 UUID.")
                    ) from error
                if parsed.version != 4 or str(parsed) != rec.uetr.lower():
                    raise ValidationError(
                        self.env._("UETR must be a canonical version 4 UUID.")
                    )
                if rec.transfer_method != "swift":
                    raise ValidationError(
                        self.env._("A UETR is only valid for a SWIFT transfer.")
                    )

    @api.constrains("invoice_ids", "company_id", "partner_id")
    def _check_supplier_bills(self):
        for rec in self:
            for bill in rec.invoice_ids:
                if (
                    bill.move_type != "in_invoice"
                    or bill.state != "posted"
                    or bill.company_id != rec.company_id
                    or bill.commercial_partner_id
                    != rec.partner_id.commercial_partner_id
                ):
                    raise ValidationError(
                        self.env._(
                            "Link only posted bills of the same supplier and company."
                        )
                    )

    def write(self, vals):
        review_fields = {
            "accounting_reviewed_by",
            "accounting_reviewed_at",
            "accounting_review_note",
            "exception_resolution_move_id",
            "no_posting_reviewed",
        }
        if review_fields.intersection(vals):
            raise UserError(self.env._("Financial review fields are protected."))
        controlled = {
            "transfer_method",
            "swift_reference",
            "uetr",
            "charge_bearer",
            "fee_currency_id",
            "bank_fee",
            "invoice_ids",
            "document_ids",
        }
        if controlled.intersection(vals):
            self._lock_remittance()
            if any(
                rec.state in ("confirmed", "cancelled", "rejected", "returned")
                for rec in self
            ):
                raise UserError(self.env._("Closed remittance details are locked."))
        return super().write(vals)

    age_days = fields.Integer(compute="_compute_followup_indicators")
    stage_days = fields.Integer(compute="_compute_followup_indicators")
    overdue_days = fields.Integer(compute="_compute_followup_indicators")
    followup_overdue = fields.Boolean(compute="_compute_followup_indicators")
    aging_band = fields.Selection(
        [
            ("current", "0–2 Days"),
            ("short", "3–7 Days"),
            ("medium", "8–15 Days"),
            ("long", "16–30 Days"),
            ("critical", "Over 30 Days"),
            ("closed", "Closed"),
        ],
        compute="_compute_followup_indicators",
    )

    @api.depends("create_date", "last_transition_at", "followup_date", "state")
    @api.depends_context("tz")
    def _compute_followup_indicators(self):
        today = fields.Date.context_today(self)
        for rec in self:
            created = rec.create_date or fields.Datetime.now()
            stage = rec.last_transition_at or created
            created_date = fields.Datetime.context_timestamp(rec, created).date()
            stage_date = fields.Datetime.context_timestamp(rec, stage).date()
            closed = rec.state in CLOSED_STATES
            end = stage_date if closed else today
            rec.age_days = max(0, (end - created_date).days)
            rec.stage_days = 0 if closed else max(0, (today - stage_date).days)
            rec.overdue_days = (
                max(0, (today - rec.followup_date).days)
                if rec.followup_date and not closed
                else 0
            )
            rec.followup_overdue = rec.overdue_days > 0
            rec.aging_band = rec._get_aging_band(closed)

    def _get_aging_band(self, closed):
        self.ensure_one()
        if closed:
            return "closed"
        if self.age_days <= 2:
            return "current"
        if self.age_days <= 7:
            return "short"
        if self.age_days <= 15:
            return "medium"
        if self.age_days <= 30:
            return "long"
        return "critical"

    @api.model
    def _cron_remittance_followup(self):
        today = fields.Date.context_today(self)
        activity_type = self.env.ref(
            "account_remittance_tracking.mail_activity_remittance_followup"
        )
        records = self.search(
            [
                ("state", "not in", list(CLOSED_STATES)),
                ("followup_date", "<", today),
                ("responsible_id", "!=", False),
                ("responsible_id.active", "=", True),
                (
                    "activity_ids",
                    "not any",
                    [("activity_type_id", "=", activity_type.id)],
                ),
            ],
            order="id",
            limit=200,
        )
        for rec in records:
            rec._schedule_overdue_activity(activity_type)
        return True

    def _schedule_overdue_activity(self, activity_type):
        self.ensure_one()
        self._lock_remittance()
        if self.state in CLOSED_STATES or not self.followup_overdue:
            return
        if self.activity_ids.filtered(
            lambda activity: activity.activity_type_id == activity_type
        ):
            return
        if self.company_id not in self.responsible_id.company_ids:
            return
        if not self.with_user(self.responsible_id).has_access("read"):
            return
        self.activity_schedule(
            activity_type_id=activity_type.id,
            date_deadline=self.followup_date,
            user_id=self.responsible_id.id,
            summary=self.env._("Overdue remittance follow-up"),
        )


class AccountRemittanceDocument(models.Model):
    _name = "account.remittance.document"
    _description = "Remittance Supporting Document"
    _order = "id desc"

    remittance_id = fields.Many2one(
        "account.remittance.tracking", required=True, ondelete="cascade", index=True
    )
    company_id = fields.Many2one(related="remittance_id.company_id", store=True)
    name = fields.Char(required=True)
    document_type = fields.Selection(
        [
            ("bank", "Bank Execution Evidence"),
            ("supplier", "Supplier Receipt Evidence"),
            ("return", "Return Evidence"),
            ("other", "Other Evidence"),
        ],
        required=True,
        default="bank",
    )
    file_name = fields.Char(required=True)
    file_data = fields.Binary(string="Document File", required=True, attachment=False)
    note = fields.Text()

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            rec = self.env["account.remittance.tracking"].browse(
                vals.get("remittance_id")
            )
            rec.ensure_one()
            rec._lock_remittance()
            if rec.pending_state:
                raise UserError(
                    self.env._("Resolve the pending approval before editing.")
                )
            if rec.state in ("confirmed", "cancelled", "rejected", "returned"):
                raise UserError(self.env._("Closed remittance details are locked."))
            self._validate_document_data(vals.get("file_data"))
        return super().create(vals_list)

    @api.model
    def _validate_document_data(self, payload):
        try:
            raw = base64.b64decode(payload or b"", validate=True)
        except (ValueError, TypeError, binascii.Error) as error:
            raise ValidationError(
                self.env._("Invalid supporting document data.")
            ) from error
        if not raw or len(raw) > 10 * 1024 * 1024:
            raise ValidationError(
                self.env._("Upload a nonempty document of at most 10 MB.")
            )

    def write(self, vals):  # pylint: disable=method-required-super
        raise UserError(self.env._("Supporting documents are read-only once added."))

    @api.ondelete(at_uninstall=False)
    def _unlink_except_uninstall(self):
        raise UserError(self.env._("Supporting documents are read-only once added."))
