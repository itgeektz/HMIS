// HMIS money actions on forms: collect payment, M-Pesa STK requests, returns and refunds, deposit refunds,
// cashier shifts. Server rules live in hmis.finance.*; every action is also available by API.
(() => {
	const PAYOUT = ["Cash", "Cheque", "Bank Transfer", "M-Pesa", "Card Reversal", "Other"];
	const payout_fields = (dflt) => [
		{ fieldname: "payout_method", label: __("Pay back by"), fieldtype: "Select", options: PAYOUT.join("\n"), default: dflt || "Cash", reqd: 1 },
		{ fieldname: "mode_of_payment", label: __("Mode of payment (optional)"), fieldtype: "Link", options: "Mode of Payment" },
		{ fieldname: "cheque_no", label: __("Cheque no."), fieldtype: "Data", depends_on: "eval:doc.payout_method=='Cheque'" },
		{ fieldname: "cheque_date", label: __("Cheque date"), fieldtype: "Date", depends_on: "eval:doc.payout_method=='Cheque'" },
		{ fieldname: "bank_reference", label: __("Reference"), fieldtype: "Data", depends_on: "eval:['Bank Transfer','Card Reversal','Other'].includes(doc.payout_method)" },
		{ fieldname: "phone", label: __("M-Pesa phone"), fieldtype: "Data", depends_on: "eval:doc.payout_method=='M-Pesa'" },
	];
	const mpesa = (args, title) => frappe.prompt([
		{ fieldname: "phone", label: __("Phone"), fieldtype: "Data", default: args.phone || "", reqd: 1 },
		{ fieldname: "amount", label: __("Amount"), fieldtype: "Currency", default: args.amount, reqd: 1 },
	], (v) => frappe.call({ method: "hmis.finance.mpesa.request_payment", args: Object.assign({}, args, v), freeze: true })
		.then((r) => frappe.show_alert({ message: __("M-Pesa request {0} sent to {1}", [r.message, v.phone]), indicator: "green" })), title || __("M-Pesa payment request"));
	window.hmis_finance = { mpesa, payout_fields };

	frappe.ui.form.on("Sales Invoice", {
		refresh(frm) {
			const d = frm.doc;
			if (d.docstatus !== 1 || !d.hmis_patient) return;
			const g = __("Patient money");
			if (!d.is_return && d.hmis_payer_role !== "Payer" && d.outstanding_amount > 0) {
				frm.add_custom_button(__("Collect payment"), () => frappe.prompt([
					{ fieldname: "mode_of_payment", label: __("Mode of payment"), fieldtype: "Link", options: "Mode of Payment", default: "Cash", reqd: 1 },
					{ fieldname: "amount", label: __("Amount"), fieldtype: "Currency", default: d.outstanding_amount },
					{ fieldname: "reference_no", label: __("Reference (M-Pesa code, card slip, cheque no.)"), fieldtype: "Data" },
				], (v) => frappe.call({ method: "hmis.finance.cashier.collect", args: Object.assign({ invoice: d.name }, v), freeze: true }).then(() => frm.reload_doc()),
				__("Collect payment")), g);
				frm.add_custom_button(__("M-Pesa request"), () => frappe.db.get_value("Patient", d.hmis_patient, "mobile").then((r) =>
					mpesa({ patient: d.hmis_patient, purpose: "Invoice", sales_invoice: d.name, company: d.company, amount: d.outstanding_amount, phone: (r.message || {}).mobile })), g);
			}
			if (!d.is_return) frm.add_custom_button(__("Return items / services"), () => frappe.new_doc("HMIS Return", { sales_invoice: d.name }), g);
			if (d.is_return && d.outstanding_amount < 0) {
				frm.add_custom_button(__("Refund"), () => frappe.new_doc("HMIS Refund", { patient: d.hmis_patient, company: d.company, source: "Credit Note",
					credit_note: d.name, amount: -d.outstanding_amount, admission: d.hmis_admission, visit: d.hmis_visit }), g);
			}
		},
	});

	frappe.ui.form.on("HMIS Admission", {
		refresh(frm) {
			if (frm.is_new()) return;
			const d = frm.doc;
			const g = __("Money");
			frm.add_custom_button(__("M-Pesa deposit request"), () => frappe.db.get_value("Patient", d.patient, "mobile").then((r) =>
				mpesa({ patient: d.patient, purpose: "Deposit", admission: d.name, company: d.company, amount: Math.max(0, (d.advance_required || 0) - (d.deposits || 0)) || null,
					phone: (r.message || {}).mobile }, __("Deposit by M-Pesa"))), g);
			if (d.patient_invoice) frm.add_custom_button(__("Final bill"), () => frappe.set_route("Form", "Sales Invoice", d.patient_invoice), g);
			if (["Bill Locked", "Discharged"].includes(d.status) || d.patient_invoice) {
				frm.add_custom_button(__("Refund deposit balance"), () => frappe.prompt(payout_fields().concat([
					{ fieldname: "reason", label: __("Reason"), fieldtype: "Small Text", default: __("Advance more than final bill"), reqd: 1 }]),
				(v) => frappe.call({ method: "hmis.ip.billing.raise_refund", args: Object.assign({ admission: d.name }, v), freeze: true }).then((r) => {
					const m = r.message || {};
					frappe.msgprint(__("Refund {0}: {1}", [m.refund, m.status]) + (m.approval ? "<br>" + __("Waiting for approval {0}", [m.approval]) : ""));
					frm.reload_doc();
				}), __("Refund deposit balance")), g);
			}
		},
	});

	frappe.ui.form.on("Patient Visit", {
		refresh(frm) {
			const d = frm.doc;
			if (frm.is_new() || d.consultation_fee_status !== "To Collect") return;
			frm.add_custom_button(__("M-Pesa: consultation fee"), () => frappe.db.get_value("Patient", d.patient, "mobile").then((r) =>
				mpesa({ patient: d.patient, purpose: "OPD Fee", visit: d.name, company: d.company, phone: (r.message || {}).mobile })), __("OPD"));
		},
	});

	frappe.ui.form.on("HMIS Return", {
		sales_invoice(frm) {
			if (!frm.doc.sales_invoice) return;
			frappe.call("hmis.hmis_finance.doctype.hmis_return.hmis_return.get_return_lines", { sales_invoice: frm.doc.sales_invoice }).then((r) => {
				frm.clear_table("items");
				(r.message || []).forEach((x) => {
					if (x.invoiced_qty - x.already_returned_qty <= 0 && x.left_value <= 0) return;
					frm.add_child("items", { invoice_item: x.invoice_item, item_code: x.item_code, item_name: x.item_name, is_stock: x.is_stock,
						invoiced_qty: x.invoiced_qty, already_returned_qty: x.already_returned_qty, rate: x.rate, qty: 0 });
				});
				frm.refresh_field("items");
				frappe.show_alert(__("Enter the quantity (or, for a service, a partial amount) to return on each line"));
			});
		},
	});

	frappe.ui.form.on("HMIS Cashier Shift", {
		refresh(frm) {
			if (frm.is_new() || frm.doc.status !== "Open") return;
			frm.add_custom_button(__("Close shift"), () => frappe.call("hmis.finance.cashier.shift_summary", { shift: frm.doc.name }).then((r) => {
				const s = r.message || {};
				const rows = Object.entries(s.by_mode || {}).map(([k, v]) => `<tr><td>${frappe.utils.escape_html(k)}</td><td style="text-align:right">${format_currency(v)}</td></tr>`).join("");
				const d = new frappe.ui.Dialog({
					title: __("Close shift"),
					fields: [
						{ fieldname: "info", fieldtype: "HTML", options: `<table class="table table-bordered">${rows}<tr><td><b>${__("Expected cash in drawer")}</b></td><td style="text-align:right"><b>${format_currency(s.expected_cash)}</b></td></tr></table>` },
						{ fieldname: "counted_cash", label: __("Cash counted"), fieldtype: "Currency", reqd: 1 },
						{ fieldname: "note", label: __("Note"), fieldtype: "Small Text" },
					],
					primary_action_label: __("Close"),
					primary_action(v) {
						frappe.call({ method: "hmis.finance.cashier.close_shift", args: Object.assign({ shift: frm.doc.name }, v), freeze: true }).then((x) => {
							d.hide();
							frappe.msgprint(__("Difference: {0}", [format_currency((x.message || {}).difference)]));
							frm.reload_doc();
						});
					},
				});
				d.show();
			}));
		},
	});
})();
