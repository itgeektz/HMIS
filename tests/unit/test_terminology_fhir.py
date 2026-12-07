import pytest

from hmis.engine import fhir_kenya as FK
from hmis.engine import terminology as T


@pytest.mark.parametrize("system,code,ok", [
	(T.HPT_GE, "GE10029", True), (T.HPT_GE, "AC10846", False), (T.HPT_AC, "AC10678", True), (T.HPT_PH, "PH10945", True),
	(T.LOINC, "14749-6", True), (T.LOINC, "14749", False), (T.ICHI, "PAM.ML.AA", True), (T.ICHI, "PAM-ML-AA", False),
	(T.SHA, "SHA-09-110", True), (T.SHA, "PMF-12-001", True), (T.SHA, "SHA-01-SC-01", True), (T.SHA, "SHA-9-110", False),
	(T.ATC, "J01CR02", True), (T.ATC, "A02BD", True), (T.ATC, "J1", False), (T.ICD11, "5A11", True), (T.ICD11, "E11.9", False),
])
def test_code_formats(system, code, ok):
	assert T.valid_code(system, code) is ok


def test_mapping_validation_rules():
	assert T.validate_mapping(T.Mapping("I1", T.SHA, "SHA-09-110", status="Draft", mapped_by="a")) == []
	errs = T.validate_mapping(T.Mapping("I1", T.SHA, "SHA-12-021", status="Approved", mapped_by="a", reviewed_by="a"))
	assert any("Others" in e for e in errs) and any("maker-checker" in e for e in errs)
	assert T.validate_mapping(T.Mapping("I1", T.SHA, None, no_code_reason="Included in per diem")) == []
	assert T.validate_mapping(T.Mapping("I1", T.SHA, None)) != []
	assert T.validate_mapping(T.Mapping("I1", T.SHA, None, no_code_reason="whatever")) != []
	assert any("strength-level" in e for e in T.validate_mapping(T.Mapping("I1", T.HPT_GE, "GE10029", local_name="ABACAVIR")))
	assert T.validate_mapping(T.Mapping("I1", T.HPT_GE, "GE10029", local_name="ABACAVIR 300MG TABS")) == []
	assert any("mapped once" in e for e in T.validate_mapping(T.Mapping("I1", T.LOINC, "14749-6", setting="IP")))
	assert any("Bad rule" in e for e in T.validate_mapping(T.Mapping("I1", T.SHA, None, rule="distance_km?25")))


def approved(**kw):
	return T.Mapping(**dict({"local_item": "AMB", "system": T.SHA, "status": "Approved", "mapped_by": "a", "reviewed_by": "b"}, **kw))


def test_resolve_sha_setting_scheme_rule():
	maps = [
		approved(code="SHA-07-001", setting="IP"),
		approved(code=None, no_code_reason="Included in per diem", setting="OP", scheme="UHC"),
		approved(code="PMF-12-001", setting="OP", scheme="PMF"),
	]
	assert T.resolve_sha(maps, "IP", "UHC").code == "SHA-07-001"
	r = T.resolve_sha(maps, "OP", "UHC")
	assert r.code is None and r.reason == "Included in per diem"
	assert T.resolve_sha(maps, "OP", "PMF").code == "PMF-12-001"
	amb = [approved(code=None, rule="distance_km<=25:SHA-01-001;>25:SHA-01-002")]
	assert T.resolve_sha(amb, "OP", "UHC", {"distance_km": 10}).code == "SHA-01-001"
	assert T.resolve_sha(amb, "IP", "UHC", {"distance_km": 40}).code == "SHA-01-002"
	assert "Capture distance_km" in T.resolve_sha(amb, "OP", "UHC").reason
	assert T.resolve_sha([approved(code="SHA-1", status="Draft")], "OP", "UHC").code is None


def test_unit_and_coverage():
	mp = T.Mapping("FBS", T.LOINC, "14771-0", unit="mmol/L")
	assert T.unit_mismatch(mp, "mmol/L") is None and "mg/dL" in T.unit_mismatch(mp, "mg/dL")
	maps = [approved(local_item="A", code="SHA-09-110"), approved(local_item="B", code=None, no_code_reason="No charge")]
	c = T.coverage(["A", "B", "C"], maps, T.SHA)
	assert (c.mapped, c.no_code, c.unmapped, c.pct) == (1, 1, ["C"], 66.7)


def visit(**kw):
	base = dict(
		visit_id="VIS-1", episode_of_care_id="EOC-9", facility_code="FID-47-105963-0", facility_name="Test Hospital",
		patient={"name": "Amina Hassan", "given": "Amina", "family": "Hassan", "gender": "F", "birth_date": "1990-05-14", "national_id": "12345678", "cr_id": "CR123", "phone": "0712345678"},
		practitioner={"id": "P1", "name": "Dr Anne", "registration_number": "A1234", "regulator": "KMPDC"},
		encounter_class="AMB", start="2026-12-07T08:00:00+03:00", end="2026-12-07T08:30:00+03:00",
		diagnoses=[{"code": "5A11", "display": "Type 2 diabetes", "final": True}],
		medications=[{"hpt_ge": "GE10160", "display": "Amoxicillin 500 mg capsule", "dose_text": "500 mg TID 5 days", "frequency_timing": {"repeat": {"frequency": 3, "period": 1, "periodUnit": "d"}}}],
		allergies=[{"hpt_ac": "AC10678", "display": "Amoxicillin"}],
		vitals={"temperature": 37.2, "pulse": 80, "bp_systolic": 120, "spo2": 98, "unknown": 1},
		referrals=[{"to_facility_code": "FID-47-115307-8", "reason_code": "5A11", "note": "Endocrinology review"}],
	)
	base.update(kw)
	return FK.VisitData(**base)


def test_bundle_shape_and_references():
	b = FK.build_bundle(visit(), profiles={"Patient": "https://fhir.dha.go.ke/StructureDefinition/ke-patient"})
	assert b["type"] == "collection" and b["id"] == "bundle-VIS-1"
	types = [e["resource"]["resourceType"] for e in b["entry"]]
	assert types[:4] == ["Patient", "Organization", "Practitioner", "Encounter"]
	assert types.count("Observation") == 4 and "ServiceRequest" in types and "AllergyIntolerance" in types
	enc = next(e["resource"] for e in b["entry"] if e["resource"]["resourceType"] == "Encounter")
	assert enc["episodeOfCare"] == [{"reference": "EpisodeOfCare/EOC-9"}] and enc["serviceProvider"]["reference"].startswith("Organization/")
	assert FK.references_resolve(b) == []
	pat = b["entry"][0]["resource"]
	assert pat["gender"] == "female" and pat["meta"]["profile"]
	assert any(i["system"].endswith("phonenumber") for i in pat["identifier"])
	obs = next(e["resource"] for e in b["entry"] if e["resource"]["id"].endswith("temperature"))
	assert obs["valueQuantity"]["system"] == "http://unitsofmeasure.org" and obs["valueQuantity"]["code"] == "Cel"
	for e in b["entry"]:
		r = e["resource"]
		if r["resourceType"] in ("Condition", "MedicationRequest", "Observation", "ServiceRequest", "AllergyIntolerance"):
			assert r["encounter"]["reference"] == "Encounter/enc-VIS-1"


def test_bundle_validation_errors():
	with pytest.raises(FK.BundleError) as e:
		FK.build_bundle(visit(
			patient={"name": "X", "gender": "M2", "phone": "987877665"},
			facility_code="", practitioner={"id": "P"},
			diagnoses=[{"code": "E11.9"}], medications=[{"display": "Amox"}], allergies=[{"display": "Pen"}],
		))
	msg = str(e.value)
	for part in ("Client Registry", "Kenyan mobile", "Gender", "Facility Registry", "registration number", "ICD-11", "HPT generic", "active-component"):
		assert part in msg


def test_security_labels_and_ucum():
	b = FK.build_bundle(visit(security_labels=["R"]))
	cond = next(e["resource"] for e in b["entry"] if e["resource"]["resourceType"] == "Condition")
	assert cond["meta"]["security"][0]["code"] == "R"
	org = next(e["resource"] for e in b["entry"] if e["resource"]["resourceType"] == "Organization")
	assert "security" not in org.get("meta", {})
	assert FK.ucum("G/DL") == "g/dL" and FK.ucum(None) is None and FK.fhir_gender("x") == "unknown"
