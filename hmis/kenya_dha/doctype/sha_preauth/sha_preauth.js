// SHA Preauth: built around SHA's reasons and the document checklist.
frappe.ui.form.on("SHA Preauth", {
	refresh(frm) {
		frm.trigger("render_reasons");
		const st = frm.doc.status;
		const api = (m, a) => frappe.call({ method: `hmis.dha.api.${m}`, args: Object.assign({ preauth: frm.doc.name }, a || {}), freeze: true }).then(() => frm.reload_doc());
		if (!frm.is_new() && st === "Draft") {
			frm.add_custom_button(__("Submit to SHA"), () => {
				frappe.db.get_value("SHA Intervention", frm.doc.intervention, ["needs_manual_preauth_approval"]).then(({ message }) => {
					if (message && message.needs_manual_preauth_approval) {
						hmis_ui.otp_prompt(__("Pre-visit authorisation (elective)"), (v) => api("submit_preauth", { otp: v.otp }));
					} else api("submit_preauth");
				});
			}).addClass("btn-primary");
		}
		if (["PENDING_DOCTOR_APPROVAL", "ACTIVE", "Queued"].includes(st)) frm.add_custom_button(__("Refresh status"), () => api("refresh_preauth")).addClass("btn-primary");
		if (st === "CLARIFICATION_REQUESTED") {
			frm.add_custom_button(__("Correct & resend"), () =>
				frappe.confirm(__("SHA has no edit call: this cancels the queried preauth and opens a corrected copy. Continue?"), () =>
					frappe.call("hmis.dha.api.correct_and_resend", { preauth: frm.doc.name }).then((r) => frappe.set_route("Form", "SHA Preauth", r.message)))).addClass("btn-danger");
		}
		if (frm.doc.previous_preauth) frm.set_intro(__("Corrects {0}", [frm.doc.previous_preauth]), "blue");
		if (st === "FINALISED" && frm.doc.valid_until) {
			frm.set_intro(__("Approved. Use before {0}; an unused elective approval expires and cannot be extended.", [frappe.datetime.str_to_user(frm.doc.valid_until)]), "green");
		}
	},
	intervention(frm) {
		if (!frm.doc.intervention) return;
		frappe.db.get_doc("SHA Intervention", frm.doc.intervention).then((iv) => {
			const notes = [];
			if (iv.needs_manual_preauth_approval) notes.push(__("Elective: SHA approves before the visit (patient OTP needed now)"));
			if (iv.requires_surgical_preauth) notes.push(__("Surgical form: surgery date, anaesthesia, doctors and implant prices"));
			if (iv.needs_doctor_authorization) notes.push(__("The doctor confirms by SMS / Practice360 after submission"));
			if ((iv.code || "").startsWith("SHA-09")) notes.push(__("Imaging: clinical indications are checked for presence and validity"));
			if (notes.length) frm.set_intro(notes.join("<br>"), "blue");
			if (!(frm.doc.items || []).length) frm.add_child("items", { description: iv.intervention_name, qty: 1, unit_price: iv.tariff || 0 });
			frm.refresh_field("items");
		});
	},
	render_reasons(frm) {
		const f = frm.get_field("sha_reasons_html");
		if (!f) return;
		const notes = (frm.doc.sha_notes || "").split("\n").filter(Boolean);
		const color = { FINALISED: "ok", CLARIFICATION_REQUESTED: "bad", REJECTED: "bad", CANCELLED: "off", EXPIRED: "off" }[frm.doc.status] || "info";
		const docs = (frm.doc.attachments || []).map((a) => hmis_ui.pill(`${a.doc_type}${a.file || a.source === "Auto" ? " ✓" : " — upload"}`, a.file || a.source === "Auto" ? "ok" : "warn")).join(" ");
		f.$wrapper.html(`<div class="hmis-card"><h5>${__("SHA decision")}</h5>
			<div style="margin-bottom:8px">${hmis_ui.pill(frm.doc.status, color)}
			${frm.doc.approved_amount ? hmis_ui.pill(__("Approved") + " " + hmis_ui.money(frm.doc.approved_amount), "ok") : ""}
			${frm.doc.requested_amount ? `<span class="hmis-muted">${__("Requested")} ${hmis_ui.money(frm.doc.requested_amount)}</span>` : ""}</div>
			${notes.length ? `<ul class="hmis-findings">${notes.map((n) => `<li>${hmis_ui.pill(n.split(":")[0], "warn")}<span>${hmis_ui.esc(n.split(":").slice(1).join(":"))}</span><span></span></li>`).join("")}</ul>`
				: `<div class="hmis-muted">${__("No notes from SHA yet")}</div>`}
			<h5 style="margin-top:12px">${__("Documents")}</h5><div>${docs || `<span class="hmis-muted">${__("None required")}</span>`}</div></div>`);
	},
});
