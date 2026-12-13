import pytest
from pydantic import ValidationError

from app.models import TriageDecision, TriageRequest

from .conftest import decision


def test_valid_decision_parses():
    d = TriageDecision.model_validate(decision())
    assert d.priority == "P3"


@pytest.mark.parametrize("field,value", [("category", "printers"), ("priority", "P5"), ("priority", "high")])
def test_out_of_range_values_are_rejected(field, value):
    with pytest.raises(ValidationError):
        TriageDecision.model_validate({**decision(), field: value})


def test_empty_reasons_are_rejected():
    with pytest.raises(ValidationError):
        TriageDecision.model_validate({**decision(), "reasons": ["  "]})


def test_more_than_five_reasons_are_rejected():
    with pytest.raises(ValidationError):
        TriageDecision.model_validate({**decision(), "reasons": [f"r{i}" for i in range(6)]})


def test_blank_action_is_rejected():
    with pytest.raises(ValidationError):
        TriageDecision.model_validate({**decision(), "action": " "})


def test_sources_are_normalised_and_deduplicated():
    d = TriageDecision.model_validate({**decision(), "sources_used": ["pol-hw-01", "POL-HW-01", "LT-0042"]})
    assert d.sources_used == ["POL-HW-01", "LT-0042"]


def test_request_limits():
    with pytest.raises(ValidationError):
        TriageRequest(text="x" * 2001)
    with pytest.raises(ValidationError):
        TriageRequest(text="broken screen", asset_tag="not a tag")
    assert TriageRequest(text="broken screen", asset_tag="LT-0042").asset_tag == "LT-0042"
