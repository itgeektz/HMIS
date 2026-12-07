import random
from datetime import datetime, timedelta

from hmis.engine import claim_scrubber as S
from hmis.engine import fraud as F
from hmis.engine import resilience as RS

NOW = datetime(2026, 12, 7, 10)


def draft(**kw):
	base = dict(
		claim_type="OUTPATIENT",
		lines=[S.ScrubLine("1", "SHA-09-055", 1, 8000, tariff_unit=8000, service_date=NOW)],
		diagnoses=["FA01.0"],
		doctors=[S.ScrubDoctor("Dr A", True)],
		attachments={"CLAIM_FORM"},
		required_docs={"CLAIM_FORM"},
		visit_start=NOW - timedelta(hours=1),
		visit_end=NOW + timedelta(hours=1),
		deadline=NOW + timedelta(days=5),
		now=NOW,
	)
	base.update(kw)
	return S.ClaimDraft(**base)


def codes(r):
	return {f.code for f in r.findings}


def test_clean_claim_passes():
	r = S.scrub(draft())
	assert r.passed and not r.findings


def test_core_blocks():
	r = S.scrub(draft(diagnoses=[], doctors=[], consent_token_valid=False, attachments=set(), required_docs={"CLAIM_FORM", "IMAGING_RESULT"}))
	assert {"NO_DIAGNOSIS", "NO_CLAIM_DOCTOR", "CONSENT_EXPIRED", "MISSING_DOC"} <= codes(r)
	msgs = [f.message for f in r.findings if f.code == "MISSING_DOC"]
	assert any("upload the signed form" in m for m in msgs) and any("attach it automatically" in m for m in msgs)


def test_line_rules_and_amount_at_risk():
	lines = [
		S.ScrubLine("1", "LAB-1", 1, 500, service_status=S.NOT_PROCESSED),
		S.ScrubLine("2", "SHA-19-119", 1, 90000, tariff_unit=80000, needs_preauth=True, preauth_status="ACTIVE"),
		S.ScrubLine("3", "KIT", 1, 3000, inside_package_of="SHA-16-001"),
		S.ScrubLine("4", "UNMAPPED", 1, 100, mapped=False),
		S.ScrubLine("5", "X", 1, 10, service_date=NOW - timedelta(days=1)),
	]
	r = S.scrub(draft(lines=lines))
	assert {"NOT_RENDERED", "ABOVE_TARIFF", "PREAUTH_NOT_FINAL", "UNBUNDLED", "UNMAPPED", "BEFORE_VISIT"} <= codes(r)
	assert r.amount_at_risk >= 500 + 10000 + 90000 + 3000 + 100


def test_deadline_duplicates_deceased_unknown():
	r = S.scrub(draft(deadline=NOW - timedelta(hours=1)))
	assert "DEADLINE_PASSED" in codes(r)
	assert "DEADLINE_NEAR" in codes(S.scrub(draft(deadline=NOW + timedelta(hours=5))))
	two = [S.ScrubLine("1", "A", 1, 1, service_date=NOW), S.ScrubLine("2", "A", 1, 1, service_date=NOW)]
	assert "DUPLICATE_LINE" in codes(S.scrub(draft(lines=two)))
	S.set_multi_allowed(["A"])
	assert "DUPLICATE_LINE" not in codes(S.scrub(draft(lines=two)))
	S.set_multi_allowed([])
	assert "DECEASED_REASON" in codes(S.scrub(draft(is_alive=False)))
	assert "UNKNOWN_PATIENT_REASON" in codes(S.scrub(draft(claim_type="EMERGENCY", beneficiary_identified=False)))
	assert "DUPLICATE_CLAIM" in codes(S.scrub(draft(duplicate_of="CLM-1")))
	assert "SHR_PENDING" in codes(S.scrub(draft(shr_confirmed=False)))


def test_fraud_low_and_high():
	assert F.assess(F.ClaimFacts(1000)).level == "Low"
	r = F.assess(F.ClaimFacts(1000, billed_after_death=True, unbundled_lines=2, icu_days_billed=5, icu_days_in_bed=2))
	assert r.level == "High" and r.signals[0].code == "BILLED_AFTER_DEATH" and r.needs_review
	assert {s.code for s in r.signals} == {"BILLED_AFTER_DEATH", "UNBUNDLING", "ICU_MISMATCH"}


def test_fraud_outlier_and_thresholds():
	peers = [1000, 1100, 900, 1050, 950, 1000, 980]
	r = F.assess(F.ClaimFacts(5000, clinician_peer_values=peers))
	assert any(s.code == "CLINICIAN_OUTLIER" for s in r.signals)
	assert F.zscore(1, [1, 1]) is None
	r = F.assess(F.ClaimFacts(100, patient_visits_window=4, consent_overrides_by_user=5, backdated_hours=72, emergency_without_triage=True))
	assert {"FREQUENT_PATIENT", "CONSENT_OVERRIDES", "BACKDATED", "ECCIF_MISCLASSIFIED"} <= {s.code for s in r.signals}
	assert 0 < r.score <= 100


def test_breaker_cycle():
	b = RS.Breaker(threshold=2, cooldown_seconds=60)
	assert b.allow(NOW)
	b.record(False, NOW)
	assert b.state == RS.CLOSED
	b.record(False, NOW)
	assert b.state == RS.OPEN and not b.allow(NOW + timedelta(seconds=30))
	assert b.allow(NOW + timedelta(seconds=61)) and b.state == RS.HALF_OPEN
	b.record(False, NOW + timedelta(seconds=62))
	assert b.state == RS.OPEN
	b.allow(NOW + timedelta(seconds=200))
	b.record(True, NOW + timedelta(seconds=200))
	assert b.state == RS.CLOSED and b.failures == 0


def test_backoff_priority_retryable():
	rng = random.Random(1)
	t1 = RS.next_attempt(1, NOW, 30, rng=rng)
	t5 = RS.next_attempt(5, NOW, 30, rng=rng)
	assert 24 <= (t1 - NOW).total_seconds() <= 36 and 384 <= (t5 - NOW).total_seconds() <= 576
	assert (RS.next_attempt(20, NOW, 30, cap_seconds=3600, jitter=0) - NOW).total_seconds() == 3600
	items = [("shr", NOW + timedelta(hours=20), "shr_bundle"), ("em", NOW + timedelta(hours=2), "emergency_claim"), ("old", None, "other")]
	assert [i[0] for i in sorted(items, key=lambda x: RS.priority(x[1], NOW, x[2]))] == ["em", "shr", "old"]
	assert RS.retryable(503) and RS.retryable(None, network_error=True) and not RS.retryable(400)
	assert "Never blocked" in RS.DEGRADED["emergency"]
