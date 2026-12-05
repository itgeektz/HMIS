from datetime import date, datetime, timedelta

import pytest

from hmis.engine import tokens as t

NOW = datetime(2026, 12, 5, 9, 30)
SP = ("OPD-MAIN", -6.7924, 39.2083, 75)  # Dar es Salaam


def test_numbering_resets_daily():
	assert t.format_token_number("opd", 7) == "OPD-007"
	assert t.next_sequence(41, date(2026, 12, 5), date(2026, 12, 5)) == 42
	assert t.next_sequence(41, date(2026, 12, 4), date(2026, 12, 5)) == 1
	assert t.next_sequence(None, None, date(2026, 12, 5)) == 1
	with pytest.raises(t.TokenError):
		t.format_token_number("OPD", 0)


@pytest.mark.parametrize(
	"cur,new,ok",
	[
		(t.ISSUED, t.CHECKED_IN, True),
		(t.ISSUED, t.REGISTERED, False),  # must prove presence first
		(t.CHECKED_IN, t.REGISTERED, True),
		(t.REGISTERED, t.AWAITING_VITALS, True),
		(t.AWAITING_VITALS, t.READY, True),
		(t.READY, t.IN_CONSULTATION, True),
		(t.IN_CONSULTATION, t.COMPLETED, True),
		(t.COMPLETED, t.READY, False),
		(t.NO_SHOW, t.CHECKED_IN, True),
		(t.CANCELLED, t.CHECKED_IN, False),
	],
)
def test_transitions(cur, new, ok):
	assert t.can_transition(cur, new) is ok
	if not ok:
		with pytest.raises(t.TokenError):
			t.assert_transition(cur, new)


def test_geofence_inside_and_outside():
	_, lat, lon, r = SP
	assert t.check_geofence(lat, lon, r, lat + 0.0003, lon, 10).inside  # ~33 m
	far = t.check_geofence(lat, lon, r, lat + 0.01, lon, 10)  # ~1.1 km
	assert not far.inside and far.distance_m > 1000


def test_geofence_rejects_poor_accuracy_and_missing():
	_, lat, lon, r = SP
	assert not t.check_geofence(lat, lon, r, lat, lon, accuracy_m=500).inside
	assert not t.check_geofence(lat, lon, r, None, None).inside
	assert not t.check_geofence(lat, lon, r, 200, 0).inside


def test_geofence_tolerance_capped():
	_, lat, lon, r = SP
	# 100 m away, accuracy 80 m: tolerance capped at r/2 = 37.5 -> allowed 112.5
	res = t.check_geofence(lat, lon, r, lat + 0.0009, lon, accuracy_m=80)
	assert res.allowed_m == pytest.approx(112.5)
	assert res.inside


def test_haversine_known_distance():
	# Dar es Salaam -> Nairobi ~ 676 km
	d = t.haversine_m(-6.7924, 39.2083, -1.2921, 36.8219)
	assert 660_000 < d < 690_000


def test_qr_sign_verify_and_rotation():
	payload = t.sign_qr("s3cret", "OPD-MAIN", NOW, rotate_minutes=30)
	assert t.verify_qr("s3cret", payload, NOW, 30) == "OPD-MAIN"
	# still OK inside the grace window
	assert t.verify_qr("s3cret", payload, NOW + timedelta(minutes=31), 30) == "OPD-MAIN"
	# too old
	assert t.verify_qr("s3cret", payload, NOW + timedelta(minutes=70), 30) is None
	# tomorrow (screenshot reuse)
	assert t.verify_qr("s3cret", payload, NOW + timedelta(days=1), 30) is None
	# wrong secret / tampered
	assert t.verify_qr("other", payload, NOW, 30) is None
	assert t.verify_qr("s3cret", payload.replace("OPD-MAIN", "LAB"), NOW, 30) is None
	assert t.verify_qr("s3cret", "garbage", NOW, 30) is None


def test_qr_service_point_with_dots():
	payload = t.sign_qr("k", "Clinic.A.OPD", NOW)
	assert t.verify_qr("k", payload, NOW) == "Clinic.A.OPD"


def test_queue_order_rules():
	items = [
		t.QueueItem("walkin-early", t.CHECKED_IN, NOW - timedelta(minutes=40)),
		t.QueueItem("appt-ontime", t.REGISTERED, NOW - timedelta(minutes=5), appointment_time=NOW - timedelta(minutes=60)),
		t.QueueItem("appt-late", t.REGISTERED, NOW - timedelta(minutes=10), appointment_time=NOW - timedelta(minutes=90)),
		t.QueueItem("emergency", t.CHECKED_IN, NOW, triage_level=1),
		t.QueueItem("elderly", t.READY, NOW - timedelta(minutes=35), is_priority_group=True),
		t.QueueItem("not-arrived", t.ISSUED, None),
		t.QueueItem("done", t.COMPLETED, NOW - timedelta(minutes=90)),
	]
	order = [i.name for i in t.queue_order(items, NOW, appointment_grace_min=60)]
	assert order[0] == "emergency"
	assert "not-arrived" not in order and "done" not in order
	# appt-ontime keeps slot (NOW-60) and beats walk-ins; elderly (-35-10 = -45) beats walkin (-40)
	assert order[1:] == ["appt-ontime", "elderly", "walkin-early", "appt-late"]


def test_wait_estimates():
	assert t.estimate_wait_minutes(1, 10, 2) == 0
	assert t.estimate_wait_minutes(5, 10, 2) == 20
	assert t.estimate_wait_minutes(3, 7, 0) == 14  # zero counters treated as 1
	assert t.provisional_time(NOW, 2, 10, 1) == NOW + timedelta(minutes=20)
	assert t.is_expired(NOW - timedelta(hours=5), NOW, 240)
	assert not t.is_expired(NOW - timedelta(hours=5), NOW, 0)
