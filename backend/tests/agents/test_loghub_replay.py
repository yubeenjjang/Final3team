import pytest

from agents.loghub_replay import detect_window, replay


@pytest.mark.parametrize("errors,expected", [(0, "normal"), (1, "normal"), (2, "fault_candidate")])
def test_fixed_window_threshold_uses_template_not_label(errors, expected):
    events = [{"template": "error : Could not connect to proxy <*>", "EventId": "ignored"}] * errors
    events += [{"template": "open through proxy <*>", "expected": "fault_candidate"}] * (10 - errors)
    assert detect_window(events)["actual"] == expected


def test_cancellation_is_not_automatically_a_connection_failure():
    assert detect_window([{"template": "error : A connection request was canceled before the completion."}] * 10)["actual"] == "normal"


def test_malformed_window_stops_instead_of_counting_as_normal():
    with pytest.raises(ValueError):
        detect_window([{"template": "open through proxy"}])


def test_duplicate_ids_are_rejected():
    sample = {"sample_id": "same", "expected": "normal", "events": []}
    with pytest.raises(ValueError, match="duplicate"):
        replay({"samples": [sample, sample]})
