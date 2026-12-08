// HMIS Admission: the inpatient command centre (bed, care team, money, care, discharge).
frappe.ui.form.on("HMIS Admission", {
	setup(frm) {
		frm.set_query("bed", () => ({ filters: { is_group: 0, hmis_bed_status: "Vacant Clean" } }));
	},
	refresh(frm) {
		if (frm.is_new()) return;
		const P = hmis_ip.pill, call = hmis_ip.call, st = frm.doc.status;
		const reload = () => frm.reload_doc();
		frm.trigger("render_banner");

		// ---- bed
		if (["Requested", "Bed Reserved"].includes(st)) {
			frm.add_custom_button(__("Reserve bed"), () => frappe.prompt([{ fieldname: "bed", fieldtype: "Link", options: "Healthcare Service Unit", label: __("Bed"), reqd: 1,
				get_query: () => ({ filters: { is_group: 0, hmis_bed_status: "Vacant Clean", service_unit_type: frm.doc.requested_room_type || undefined } }) }],
				(v) => call("hmis.ip.admission.reserve_bed", { admission: frm.doc.name, bed: v.bed }).then(reload), __("Reserve bed")), __("Bed"));
			frm.add_custom_button(__("Cancel admission"), () => frappe.prompt([{ fieldname: "reason", fieldtype: "Small Text", reqd: 1, label: __("Reason") }],
				(v) => call("hmis.ip.admission.cancel_admission", { admission: frm.doc.name, reason: v.reason }).then(reload)), __("Bed"));
		}
		if (st === "Bed Reserved") {
			frm.add_custom_button(__("Receive at ward"), () => frappe.prompt([{ fieldname: "scan", fieldtype: "Data", label: __("Scan wristband"), reqd: 1 }],
				(v) => call("hmis.ip.admission.receive_at_ward", { admission: frm.doc.name, scan: v.scan }).then(reload), __("Confirm identity"))).addClass("btn-primary");
		}
		if (!["Cancelled"].includes(st)) frm.add_custom_button(__("Print wristband"), () => frappe.utils.print(frm.doctype, frm.doc.name, "HMIS Wristband"), __("Bed"));
		if (["Admitted", "Discharge Initiated"].includes(st)) {
			frm.add_custom_button(__("Transfer"), () => frappe.prompt([
				{ fieldname: "to_bed", fieldtype: "Link", options: "Healthcare Service Unit", label: __("To bed"), reqd: 1, get_query: () => ({ filters: { is_group: 0, hmis_bed_status: "Vacant Clean" } }) },
				{ fieldname: "reason", fieldtype: "Small Text", label: __("Reason"), reqd: 1 },
			], (v) => frappe.db.insert({ doctype: "HMIS Transfer Request", admission: frm.doc.name, to_bed: v.to_bed, reason: v.reason }).then((t) =>
				frappe.show_alert({ message: __("Transfer {0} sent to the receiving station", [t.name]), indicator: "green" })), __("Transfer request")), __("Bed"));
			frm.add_custom_button(__("Care team"), () => frappe.prompt([
				{ fieldname: "role", fieldtype: "Select", label: __("Role"), options: "Primary Consultant\nAssistant Doctor\nWard Doctor\nPrimary Nurse", reqd: 1 },
				{ fieldname: "practitioner", fieldtype: "Link", options: "Healthcare Practitioner", label: __("Practitioner") },
				{ fieldname: "user", fieldtype: "Link", options: "User", label: __("User (nurse)") },
				{ fieldname: "reason", fieldtype: "Data", label: __("Reason (required to change the consultant)") },
			], (v) => call("hmis.ip.admission.set_care_team", Object.assign({ admission: frm.doc.name }, v)).then(reload), __("Care team")), __("Bed"));
		}

		// ---- money
		if (!["Cancelled", "Discharged"].includes(st)) {
			frm.add_custom_button(__("Collect advance"), () => frappe.prompt([
				{ fieldname: "amount", fieldtype: "Currency", label: __("Amount"), reqd: 1, default: Math.max(0, (frm.doc.advance_required || 0) - (frm.doc.deposits || 0)) },
				{ fieldname: "mode_of_payment", fieldtype: "Link", options: "Mode of Payment", label: __("Mode") },
				{ fieldname: "reference_no", fieldtype: "Data", label: __("Reference (M-Pesa, card)") },
			], (v) => call("hmis.ip.billing.collect_deposit", Object.assign({ admission: frm.doc.name }, v)).then(reload), __("Advance")), __("Billing"));
			frm.add_custom_button(__("Interim bill"), () => hmis_ip.bill(frm.doc.name), __("Billing"));
			frm.add_custom_button(__("Raise credit limit"), () => hmis_ip.approval("Credit Limit", frm.doc.name), __("Billing"));
			frm.add_custom_button(__("Discount a line"), () => frappe.prompt([
				{ fieldname: "charge", fieldtype: "Link", options: "HMIS IP Charge", label: __("Line"), reqd: 1, get_query: () => ({ filters: { admission: frm.doc.name, status: "Active" } }) },
			], (v) => hmis_ip.approval("Discount", frm.doc.name, { charge: v.charge })), __("Billing"));
		}

		// ---- care
		if (["Admitted", "Discharge Initiated"].includes(st)) {
			const ctx = { patient: frm.doc.patient, admission: frm.doc.name, visit: frm.doc.visit, after: reload };
			frm.add_custom_button(__("Nursing forms"), () => hmis_ip.form_picker("Nursing Station", ctx), __("Care"));
			frm.add_custom_button(__("Note"), () => frappe.new_doc("HMIS Clinical Note", { admission: frm.doc.name, patient: frm.doc.patient, note_type: "Ward Round" }), __("Care"));
			frm.add_custom_button(__("Prescribe"), () => frappe.new_doc("HMIS IP Medication Order", { admission: frm.doc.name, start: frappe.datetime.now_datetime() }), __("Care"));
			frm.add_custom_button(__("Medication chart"), () => hmis_ip.chart(frm.doc.name, frm.doc.patient), __("Care"));
			frm.add_custom_button(__("Indent to pharmacy"), () => frappe.new_doc("HMIS IP Indent", { indent_type: "Patient", admission: frm.doc.name, nursing_station: frm.doc.nursing_station }), __("Care"));
			frm.add_custom_button(__("Return medicines"), () => call("hmis.ip.medication.return_window", { admission: frm.doc.name }).then((rows) => {
				if (!rows || !rows.length) return frappe.msgprint(__("Nothing left to return"));
				frappe.new_doc("HMIS IP Return", { admission: frm.doc.name }).then(() => {
					const f = cur_frm; f.clear_table("items");
					rows.forEach((r) => f.add_child("items", { item_code: r.item_code, balance: r.balance, qty: r.balance }));
					f.refresh_field("items");
				});
			}), __("Care"));
			frm.add_custom_button(__("Bedside test"), () => frappe.new_doc("HMIS Bedside Test", { admission: frm.doc.name }), __("Care"));
			frm.add_custom_button(__("Refer"), () => frappe.new_doc("HMIS IP Referral", { admission: frm.doc.name }), __("Care"));
			frm.add_custom_button(__("Reconcile medicines"), () => frappe.new_doc("HMIS Medication Reconciliation", { admission: frm.doc.name, stage: "Admission" }), __("Care"));
		}
		frm.add_custom_button(__("History"), () => hmis_ip.history(frm.doc.patient), __("Care"));

		// ---- discharge
		if (st === "Admitted") frm.add_custom_button(__("Start discharge"), () => frappe.prompt([
			{ fieldname: "discharge_type", fieldtype: "Select", label: __("Type"), options: "Normal\nReferred\nAgainst Medical Advice\nAbsconded\nDeceased", default: "Normal" },
			{ fieldname: "fit", fieldtype: "Check", label: __("Clinically fit for discharge"), default: 1 },
			{ fieldname: "note", fieldtype: "Small Text", label: __("Note") },
		], (v) => call("hmis.ip.discharge.initiate", Object.assign({ admission: frm.doc.name }, v)).then(reload), __("Start discharge")), __("Discharge"));
		if (frm.doc.discharge_summary) frm.add_custom_button(__("Discharge summary"), () => frappe.set_route("Form", "HMIS Discharge Summary", frm.doc.discharge_summary), __("Discharge"));
		if (st === "Ready for Billing") frm.add_custom_button(__("Lock bill"), () => frappe.confirm(__("Lock the bill and confirm the discharge bill? New charges will need a credit note."),
			() => call("hmis.ip.discharge.lock_bill", { admission: frm.doc.name }).then(reload)), __("Discharge")).addClass("btn-primary");
		if (st === "Bill Locked") {
			frm.add_custom_button(__("Refund advance"), () => call("hmis.ip.billing.raise_refund", { admission: frm.doc.name }).then((r) =>
				frappe.msgprint(r.approval ? __("Refund needs approval: {0}", [r.approval]) : __("Refund {0} posted", [format_currency(r.amount)]))), __("Discharge"));
			frm.add_custom_button(__("Issue gate pass"), () => frappe.prompt([{ fieldname: "wristband_removed", fieldtype: "Check", label: __("Wristband removed"), default: 0 }],
				(v) => call("hmis.ip.discharge.issue_gate_pass", { admission: frm.doc.name, wristband_removed: v.wristband_removed }).then((gp) => {
					frappe.utils.print("HMIS Gate Pass", gp, "HMIS Gate Pass"); reload();
				}), __("Gate pass checklist")), __("Discharge")).addClass("btn-primary");
		}
		if (["Discharge Initiated", "Ready for Billing", "Bill Locked", "Discharged"].includes(st)) {
			frm.add_custom_button(__("Reverse discharge"), () => frappe.prompt([
				{ fieldname: "reason", fieldtype: "Small Text", label: __("Reason (condition worse, error...)"), reqd: 1 },
				{ fieldname: "approval", fieldtype: "Link", options: "HMIS Approval Request", label: __("Approval (needed after the gate pass)"),
					get_query: () => ({ filters: { admission: frm.doc.name, request_type: "Reversal", status: "Approved" } }) },
			], (v) => call("hmis.ip.discharge.reverse", Object.assign({ admission: frm.doc.name }, v)).then(reload), __("Reverse discharge")), __("Discharge"));
		}
	},

	render_banner(frm) {
		const P = hmis_ip.pill, M = hmis_ip.M, E = hmis_ip.E;
		const host = frm.layout.wrapper.find(".hmis-ip-host").length ? frm.layout.wrapper.find(".hmis-ip-host") : $(`<div class="hmis-ip-host" style="padding:12px 15px 0"></div>`).prependTo(frm.layout.wrapper);
		const colour = { Requested: "info", "Bed Reserved": "info", Admitted: "ok", "Discharge Initiated": "warn", "Ready for Billing": "warn", "Bill Locked": "warn", Discharged: "off", Cancelled: "off" };
		const team = (frm.doc.care_team || []).filter((m) => m.active).map((m) => `${E(m.role)}: <b>${E(m.practitioner_name || m.user || "")}</b>`).join(" · ");
		const avail = (frm.doc.deposits || 0) + (frm.doc.credit_limit || 0);
		host.html(`<div class="hmis-card" style="display:flex;gap:16px;flex-wrap:wrap;align-items:center">
			<div>${P(__(frm.doc.status), colour[frm.doc.status])} ${frm.doc.emergency ? P(__("Emergency"), "bad") : ""} ${P(__(frm.doc.visit_type), "off")}</div>
			<div><span class="hmis-muted">${__("Bed")}</span> <b>${E(frm.doc.bed || "-")}</b> <span class="hmis-muted">${E(frm.doc.room_type || "")} · ${E(frm.doc.nursing_station || "")}</span></div>
			<div class="hmis-muted" style="flex:1">${team || __("No care team yet")}</div>
			<div><span class="hmis-muted">${__("Bill")}</span> <b>${M(frm.doc.running_total)}</b> <span class="hmis-muted">/ ${__("advance + credit")} ${M(avail)}</span>
			${frm.doc.advance_required > (frm.doc.deposits || 0) ? P(__("Advance short by {0}", [M(frm.doc.advance_required - (frm.doc.deposits || 0))]), "warn") : ""}</div></div>
			<div class="hmis-ip-discharge"></div>`);
		if (["Discharge Initiated", "Ready for Billing", "Bill Locked"].includes(frm.doc.status)) {
			hmis_ip.call("hmis.ip.discharge.status", { admission: frm.doc.name }, false).then((s) => {
				const rows = (s.clearances || []).map((c) => `<tr><td>${E(c.clearance_type)}</td><td>${P(__(c.status), c.status === "Pending" ? (c.mandatory ? "warn" : "off") : "ok")}</td>
					<td class="hmis-muted">${E(c.department_role || "")}</td><td class="hmis-muted">${E(c.cleared_by || "")}</td>
					<td>${c.status === "Pending" ? `<button class="btn btn-xs btn-default" data-c="${E(c.name)}">${__("Clear")}</button>${!c.mandatory ? ` <button class="btn btn-xs btn-default" data-w="${E(c.name)}">${__("Waive")}</button>` : ""}` : ""}</td></tr>`).join("");
				const $d = host.find(".hmis-ip-discharge").html(`<div class="hmis-card"><h5>${__("Discharge clearances")} ${s.summary_signed ? P(__("Summary signed"), "ok") : P(__("Summary not signed"), "warn")}</h5>
					<table class="hmis-table"><tbody>${rows}</tbody></table>${s.missing.length ? `<div class="hmis-muted" style="margin-top:6px">${__("Waiting for")}: ${E(s.missing.join(", "))}</div>` : ""}</div>`);
				const done = () => frm.reload_doc();
				$d.find("[data-c]").on("click", (e) => frappe.prompt([{ fieldname: "remarks", fieldtype: "Small Text", label: __("Remarks") }],
					(v) => hmis_ip.call("hmis.ip.discharge.clear", { clearance: $(e.currentTarget).data("c"), remarks: v.remarks }).then(done)));
				$d.find("[data-w]").on("click", (e) => hmis_ip.call("hmis.ip.discharge.clear", { clearance: $(e.currentTarget).data("w"), waive: 1 }).then(done));
			});
		}
	},
});
