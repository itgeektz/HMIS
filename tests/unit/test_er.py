from datetime import datetime, timedelta

import pytest

from hmis.engine import er as E

T0 = datetime(2026, 12, 9, 10, 0)


def test_tews_bands():
	ok = E.Vitals("Walking", 16, 80, 120, 37, "Alert", False)
	assert E.tews(ok) == (1, [])  # RR 16 scores 1
	bad = E.Vitals("Stretcher/immobile", 32, 135, 68, 39.5, "Pain", True)
	assert E.tews(bad)[0] == 2 + 3 + 3 + 3 + 2 + 2 + 1
	assert E.tews(E.Vitals(rr=12))[1] == ["mobility", "heart rate", "systolic BP", "temperature", "AVPU"]


def test_sats_levels_and_discriminator_upgrade_only():
	assert [E.sats_level(s) for s in (0, 3, 5, 7)] == ["Green", "Yellow", "Orange", "Red"]
	assert E.sats_level(2, "Orange") == "Orange"  # very urgent sign upgrades
	assert E.sats_level(8, "Yellow") == "Red"  # never downgrades


def test_triage_override_needs_reason():
	v = E.Vitals("Walking", 12, 80, 120, 37, "Alert", False)
	lv, score = E.triage("SATS", v)
	assert (lv.name, score) == ("Green", 0)
	with pytest.raises(E.ERRuleError, match="reason"):
		E.triage("SATS", v, chosen="Orange")
	assert E.triage("SATS", v, chosen="Orange", override_reason="chest pain")[0].name == "Orange"
	with pytest.raises(E.ERRuleError, match="Enter"):
		E.triage("SATS", E.Vitals(rr=12))
	assert E.triage("ESI", chosen="ESI 2")[0].target_minutes == 10
	with pytest.raises(E.ERRuleError):
		E.triage("Manchester")


def test_overdue_targets():
	orange = E.level("SATS", "Orange")
	assert E.overdue(T0, None, None, T0 + timedelta(minutes=11), 10, None) == ["not triaged within 10 min"]
	assert E.overdue(T0, T0 + timedelta(minutes=5), None, T0 + timedelta(minutes=16), 10, orange) == ["not seen by a doctor within 10 min (Orange)"]
	assert E.overdue(T0, T0, T0 + timedelta(minutes=3), T0 + timedelta(hours=5), 10, orange) == []


def test_observation_blocks_and_limit():
	assert E.observation_blocks(T0, T0 + timedelta(hours=5), 6) == 1
	assert E.observation_blocks(T0, T0 + timedelta(hours=6, minutes=1), 6) == 2
	assert E.observation_blocks(T0, T0, 6) == 1
	assert E.observation_exceeded(T0, T0 + timedelta(hours=25), 24) and not E.observation_exceeded(T0, T0 + timedelta(hours=23), 24)


def test_flow_and_disposition_rules():
	assert E.move("Waiting Triage", "Triaged") == "Triaged"
	with pytest.raises(E.ERRuleError):
		E.move("Discharged", "Under Treatment")
	with pytest.raises(E.ERRuleError, match="doctor"):
		E.check_disposition("Discharged")
	E.check_disposition("Discharged", has_doctor=True)
	with pytest.raises(E.ERRuleError, match="cause"):
		E.check_disposition("Died", death_time=T0)
	E.check_disposition("Died", death_time=T0, cause="Cardiac arrest")
	with pytest.raises(E.ERRuleError, match="facility"):
		E.check_disposition("Referred", has_doctor=True)
	with pytest.raises(E.ERRuleError, match="signed"):
		E.check_disposition("LAMA")
	E.check_disposition("Absconded")


def test_mci_ids_and_kpis():
	assert E.mci_ids("MCI-261209", 3) == ["MCI-261209-001", "MCI-261209-002", "MCI-261209-003"]
	with pytest.raises(E.ERRuleError):
		E.mci_ids("X", 0)
	cases = [E.CaseTimes(T0, T0 + timedelta(minutes=4), T0 + timedelta(minutes=20), T0 + timedelta(hours=2), "Yellow", "Discharged"),
		E.CaseTimes(T0, T0 + timedelta(minutes=8), None, T0 + timedelta(hours=1), "Green", "Absconded")]
	k = E.kpis(cases)
	assert (k["median_door_to_triage_min"], k["median_door_to_doctor_min"], k["left_without_being_seen"]) == (6.0, 20.0, 1)
	assert k["dispositions"] == {"Discharged": 1, "Absconded": 1}
