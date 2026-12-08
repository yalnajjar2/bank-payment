# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl.html).
import base64
import binascii
import uuid

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError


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
