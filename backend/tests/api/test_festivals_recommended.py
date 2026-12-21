import pytest

RECOMMENDED_PATH = "/api/v1/festivals/recommended"


@pytest.mark.parametrize("params", [
    {"date_from": "2026-12-21", "date_to": "2026-12-20"},
    {"date_from": "2026-1-02"},
    {"date_to": "2026-02-30"},
    {"date_to": "2026-12-20T00:00:00"},
    {"region": "UNKNOWN"},
])
def test_recommended_validates_dates_and_region(client, params):
    response = client.get(RECOMMENDED_PATH, params=params)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


def test_recommended_accepts_catalog_filters_and_keeps_fallback(client):
    response = client.get(RECOMMENDED_PATH, params={
        "scenarios": "family_relaxed", "region": "SEOUL", "date_from": "2026-12-21", "date_to": "2026-12-21",
    })

    assert response.status_code == 200
    assert response.json() == {
        "items": [], "score_version": "nol-types-v1", "total": 0, "page": 1, "page_size": 20,
        "fallback": "all_festivals",
    }
