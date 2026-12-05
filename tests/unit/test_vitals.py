import pytest

from hmis.engine import vitals as v


@pytest.mark.parametrize(
	"raw,expected",
	[("37.2", 37.2), ("37.2 C", 37.2), ("88 bpm", 88.0), (98.6, 98.6), ("", None), (None, None), ("abc", None)],
)
def test_to_float(raw, expected):
	assert v.to_float(raw) == expected


def test_temperature_fahrenheit_auto_convert():
	assert v.normalise_temperature("98.6") == 37.0
	assert v.normalise_temperature("38.5") == 38.5


def test_bmi_metres_and_cm():
	assert v.bmi(1.75, 70) == 22.9
	assert v.bmi(175, 70) == 22.9
	assert v.bmi(None, 70) is None
	assert v.bmi_category(22.9) == "Normal"
	assert v.bmi_category(31) == "Obese"
	assert v.bmi_category(17) == "Underweight"


def test_news2_normal_adult():
	r = v.news2(40, respiratory_rate=16, spo2=98, systolic_bp=120, pulse=72, temperature=37)
	assert r.score == 0 and r.risk == "Low" and r.complete


def test_news2_single_red_parameter():
	r = v.news2(40, respiratory_rate=16, spo2=98, systolic_bp=88, pulse=72, temperature=37)
	assert r.score == 3 and r.risk == "Low-Medium"


def test_news2_medium_and_high():
	med = v.news2(50, respiratory_rate=22, spo2=95, systolic_bp=105, pulse=95, temperature=38.2)
	assert med.score == 2 + 1 + 1 + 1 + 1 and med.risk == "Medium"
	high = v.news2(70, respiratory_rate=26, spo2=90, on_oxygen=True, systolic_bp=88, pulse=135, consciousness="Confused", temperature=39.5)
	assert high.score == 3 + 3 + 2 + 3 + 3 + 3 + 2 and high.risk == "High"


def test_news2_band_edges():
	c = v.news2_components(respiratory_rate=8, spo2=96, systolic_bp=220, pulse=40, temperature=35.0)
	assert c == {"respiratory_rate": 3, "spo2": 0, "oxygen": 0, "systolic_bp": 3, "pulse": 3, "consciousness": 0, "temperature": 3}
	c = v.news2_components(respiratory_rate=12, spo2=94, systolic_bp=111, pulse=51, temperature=36.1)
	assert sum(c.values()) == 1  # spo2 94 -> 1


def test_news2_not_for_children_and_incomplete():
	assert v.news2(10, respiratory_rate=30) is None
	r = v.news2(None, pulse=80)
	assert r is not None and not r.complete


def test_flags_adult_and_child_ranges():
	flags = v.flag_vitals({"pulse": "135", "bp_systolic": 150, "temperature": "36.8"}, 45, v.DEFAULT_ADULT_RANGES)
	levels = {f.parameter: f.level for f in flags}
	assert levels == {"pulse": "Critical High", "bp_systolic": "High"}
	assert v.has_critical(flags)
	child = v.flag_vitals({"pulse": 110, "respiratory_rate": 50}, 5, v.DEFAULT_ADULT_RANGES)
	assert {f.parameter: f.level for f in child} == {"respiratory_rate": "Critical High"}
	infant = v.flag_vitals({"pulse": 90}, 0.5, v.DEFAULT_ADULT_RANGES)
	assert infant[0].level == "Low"


def test_flags_ignore_unknown_and_empty():
	assert v.flag_vitals({"pulse": "", "foo": 3}, 30, v.DEFAULT_ADULT_RANGES) == []
