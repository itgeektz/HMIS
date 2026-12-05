import pytest

from hmis.engine import icd11


@pytest.mark.parametrize(
	"code",
	["1A00", "BA00.Z", "2C25.0", "8B11.5Z", "ca40.0", " 5A11 ", "NC72.2&XJ4F1/PB11", "QA00", "SA00", "1C62.1&XS25"],
)
def test_valid(code):
	assert icd11.is_valid(code), code


@pytest.mark.parametrize(
	"code",
	["", "I10", "E11.9", "1I00", "1O00", "XN678", "BA00.ZZZ", "BA0", "1A00&BAD", "AB-12"],
)
def test_invalid(code):
	assert not icd11.is_valid(code), code


def test_parse_chapter_and_parts():
	p = icd11.parse("NC72.2&XJ4F1/PB11")
	assert p.stem == "NC72.2" and p.parts == ["NC72.2", "XJ4F1", "PB11"]
	assert p.chapter == "22"
	assert icd11.parse("6A70").chapter_title.startswith("Mental")


def test_extension_cannot_be_primary():
	with pytest.raises(icd11.ICD11Error):
		icd11.parse("XN678")


def test_prefix_matching():
	assert icd11.matches_prefix("5A11", ["5A1"])
	assert icd11.matches_prefix("1C62.1&XS25", ["1C6"])
	assert not icd11.matches_prefix("5B11", ["5A1"])
	assert icd11.any_matches(["CA40.0", "5A11"], ["5A1", ""])
	assert not icd11.any_matches([], ["5A1"])


def test_split_prefixes():
	assert icd11.split_prefixes("5a1, 1C6;\n6") == ["5A1", "1C6", "6"]
	assert icd11.split_prefixes(None) == []
