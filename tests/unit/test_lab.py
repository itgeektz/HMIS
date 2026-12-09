from datetime import date, datetime

import pytest

from hmis.engine import lab as L

D = date(2026, 12, 8)


def req(name, test, spec, cont, order="O1", **kw):
	return L.Request(name, "P1", "V1", order, test, spec, cont, **kw)


def test_default_number_format_matches_spec():
	f = L.NumberFormat()
	p = L.number_prefix(f, "nwh", D)
	assert p == "NWH20261208S"
	assert L.format_number(p, 1, f) == "NWH20261208S00001"
	assert L.number_length(f, "NWH") == 17
	# Default ignores custom components
	assert L.number_prefix(L.NumberFormat("Default", False, "YYMMDD", "X", 3), "NWH", D) == "NWH20261208S"


def test_custom_format_and_counter_limit():
	f = L.NumberFormat("Custom", True, "YYMMDD", "", 5)
	assert L.format_number(L.number_prefix(f, "NWP", D), 7, f) == "NWP26120800007"
	assert L.number_length(f, "NWP") == 14
	with pytest.raises(L.LabRuleError):
		L.format_number("X", 100000, f)
	with pytest.raises(L.LabRuleError):
		L.number_prefix(f, "", D)
	assert L.number_prefix(L.NumberFormat("Custom", False, "None", "", 8), "", D) == ""


def test_analyser_limits():
	L.check_analysers(L.NumberFormat(), "NWH", [("BC-5380", 20, False), ("Unknown", 0, False)])
	with pytest.raises(L.LabRuleError, match="at most 14"):
		L.check_analysers(L.NumberFormat(), "NWH", [("Old", 14, False)])
	with pytest.raises(L.LabRuleError, match="digits only"):
		L.check_analysers(L.NumberFormat(), "NWH", [("Numeric", 30, True)])
	L.check_analysers(L.NumberFormat("Custom", False, "YYMMDD", "", 5), "", [("Numeric", 12, True)])


def test_grouping_example_from_spec():
	rs = [req("r1", "CBC", "Whole Blood", "EDTA"), req("r2", "HbA1c", "Whole Blood", "EDTA"), req("r3", "Glucose", "Plasma", "Fluoride"),
		req("r4", "Urea", "Serum", "Plain"), req("r5", "Creatinine", "Serum", "Plain"), req("r6", "LFT", "Serum", "SST")]
	reuse, groups = L.plan_samples(rs)
	assert sorted(map(sorted, groups.values())) == [["r1", "r2"], ["r3"], ["r4", "r5"], ["r6"]]
	assert set(reuse.values()) == {None}


def test_reuse_open_sample_only_before_collection_and_same_order():
	rs = [req("r1", "CBC", "Whole Blood", "EDTA")]
	open_ = [L.OpenSample("S1", "P1", "V1", "O1", "Whole Blood", "EDTA", "Labelled")]
	assert list(L.plan_samples(rs, open_)[0].values()) == ["S1"]
	open_[0].status = "Collected"
	assert list(L.plan_samples(rs, open_)[0].values()) == [None]
	other = [L.OpenSample("S2", "P1", "V1", "O2", "Whole Blood", "EDTA", "Labelled")]
	assert list(L.plan_samples(rs, other)[0].values()) == [None]


def test_no_silent_defaults_and_no_double_sample():
	with pytest.raises(L.LabRuleError, match="Specimen and container"):
		L.plan_samples([req("r1", "CBC", "Whole Blood", None)])
	with pytest.raises(L.LabRuleError, match="already have a sample"):
		L.plan_samples([req("r1", "CBC", "Whole Blood", "EDTA", sample="S1", status="Labelled")])
	L.plan_samples([req("r1", "CBC", "Whole Blood", "EDTA", status="Awaiting Recollection")])


def test_sample_flow_and_decollect():
	assert L.sample_move("Labelled", "Collected") == "Collected"
	assert L.sample_move("Collected", "Labelled") == "Labelled"  # De-Collect keeps the number
	with pytest.raises(L.LabRuleError):
		L.sample_move("Received", "Labelled")
	with pytest.raises(L.LabRuleError):
		L.sample_move("Rejected", "Collected")  # rejection is final
	assert L.can_decollect("Handed Over") and not L.can_decollect("Received")
	with pytest.raises(L.LabRuleError):
		L.check_patient_match("P1", "P2")
	assert L.handover_check(["S1", "S2", "S3"], ["S1", "S3", "S9"]) == (["S2"], ["S9"])
	now = datetime(2026, 12, 8, 12, 0)
	assert L.is_overdue(datetime(2026, 12, 8, 10, 0), 60, now) and not L.is_overdue(datetime(2026, 12, 8, 11, 30), 60, now)


def test_dispatch_checkbox_and_override():
	assert L.dispatch_default([True, True]) and not L.dispatch_default([True, False]) and not L.dispatch_default([])
	assert L.dispatch_route(True, False) == ("Outsourced", True)
	assert L.dispatch_route(False, False) == ("In-house", False)


def T(status, **kw):
	return L.TestState("t", status, **kw)


def test_in_house_flow_and_skip_proceed():
	t = T(L.RECEIVED)
	assert L.eligible(t, "save") == "load it to a run first"
	assert L.eligible(T(L.RECEIVED, skip_proceed=True), "save") is None  # LAB-007
	assert L.status_after(t, "load") == (L.IN_RUN, 0)
	t = T(L.ENTERED, has_results=True, verify_levels=2)
	assert L.eligible(t, "release") == "needs verification level 1"
	assert L.status_after(t, "verify") == (L.VERIFIED_L1, 1)
	t = T(L.VERIFIED_L1, has_results=True, verify_levels=2, verified=1)
	assert L.status_after(t, "verify") == (L.VERIFIED_L2, 2)
	t = T(L.VERIFIED_L2, has_results=True, verify_levels=2, verified=2)
	assert L.eligible(t, "release") is None and L.eligible(t, "verify") == "needs no further verification"


def test_unsaved_changes_block_verification():
	t = T(L.ENTERED, has_results=True, unsaved=True)
	assert "unsaved" in L.eligible(t, "verify") and "unsaved" in L.eligible(t, "release")


def test_send_back_and_amend():
	assert L.status_after(T(L.VERIFIED_L2, verified=2), "send_back") == (L.ENTERED, 0)
	assert L.eligible(T(L.RELEASED), "send_back") == "is Released"
	assert L.eligible(T(L.ENTERED), "amend") == "is not released"
	assert L.eligible(T(L.RELEASED, open_amendment=True), "amend") == "already has an open amendment"
	assert L.status_after(T(L.RELEASED), "amend") == (L.AMENDING, 0)
	t = T(L.AMENDING, has_results=True, verify_levels=1)
	assert L.eligible(t, "release") == "needs verification level 1"
	assert L.status_after(t, "verify") == (L.AMENDING, 1)
	with pytest.raises(L.LabRuleError):
		L.amend_check(" ")
	assert L.release_needs_cosign(2) and not L.release_needs_cosign(1)


def test_outsourced_flow_and_result_mode():
	t = T(L.OUT_PENDING, route="Outsourced")
	assert L.eligible(t, "save") == "not sent to a centre yet"
	assert L.status_after(t, "mark_outsourced") == (L.OUT_SENT, 0)
	t = T(L.OUT_SENT, route="Outsourced")
	assert L.eligible(t, "save") is None and L.status_after(t, "save") == (L.OUT_RESULT, 0)
	assert L.result_mode(None, "Upload") == "Upload"
	with pytest.raises(L.LabRuleError):
		L.result_mode("Entry", "Upload")
	L.check_upload("report.PDF", 1000)
	with pytest.raises(L.LabRuleError):
		L.check_upload("r.docx", 10)
	with pytest.raises(L.LabRuleError):
		L.check_upload("r.pdf", 16 * 1024 * 1024)


def test_bulk_actions_are_test_wise():
	ts = [L.TestState("a", L.ENTERED, has_results=True), L.TestState("b", L.RECEIVED), L.TestState("c", L.RELEASED, has_results=True, verified=1)]
	ok, skipped = L.split_eligible(ts, "verify")
	assert ok == ["a"] and set(skipped) == {"b", "c"}


def test_cancel_only_before_result():
	assert L.eligible(T(L.RECEIVED), "cancel") is None
	assert L.eligible(T(L.ENTERED, has_results=True), "cancel") == "has a result; amend it instead"


def test_summary_and_print_plan():
	assert L.summary([L.RELEASED, L.IN_RUN, "Awaiting Sample"]) == "3 tests: 1 awaiting sample, 1 in run, 1 released"
	assert L.summary([]) == "No lab tests"
	items = [L.PrintItem("a", L.RELEASED), L.PrintItem("b", L.ENTERED), L.PrintItem("c", L.RELEASED, "Outsourced", "Upload"),
		L.PrintItem("d", L.RELEASED, "Outsourced", "Entry")]
	assert L.print_plan(items) == (["a", "d"], ["c"], ["b"])


def test_importer_proposals():
	from hmis.lab.importer import propose, propose_rows

	assert propose("CBC", "edta", None)[:2] == ("Whole Blood", "EDTA")
	sp, ct, fl = propose("Calcium", "Blood", "Serum Separator Tube")
	assert (sp, ct) == ("Serum", "SST") and any("SST" in f for f in fl)
	assert propose("Culture", "Sputum", "Urine Container")[1] == "Sterile Container"
	assert propose("Glucose", "Plasma", None)[:2] == ("Plasma (Fluoride)", "Fluoride")
	assert propose("X", "rapid", None)[0] is None
	assert propose("Vit D", None, None, "OUTSIDE TEST")[0] is None
	rows = propose_rows([{"Item code": "A1", "Item (L1 name)": "x", "Sample type": "Urine"}, {"Item code": "A1", "Item (L1 name)": "y", "Sample type": "Urine"}])
	assert "duplicate item code" in rows[1]["Flag"]
