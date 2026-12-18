"""The Sheets fake against the values.append shape (as remembered, see its .meta.json)."""

from __future__ import annotations

import csv
import json

from fakes.sheets_api import column_letter, create_app
from tests.helpers import ROOT, client_for

URL = "/v4/spreadsheets/demo-leads/values/Leads!A1:append"
Q = {
    "valueInputOption": "RAW",
    "insertDataOption": "INSERT_ROWS",
    "includeValuesInResponse": "true",
}
SHAPE = ROOT / "tests" / "fixtures" / "sheets" / "values-append-response.json"


def body(*rows):
    return {"range": "Leads!A1", "majorDimension": "ROWS", "values": [list(r) for r in rows]}


def keys(v):
    if isinstance(v, dict):
        return {k: keys(x) for k, x in v.items()}
    if isinstance(v, list):
        return [keys(v[0])] if v else []
    return type(v).__name__


def test_append_answers_in_the_documented_shape_and_writes_csv(tmp_path):
    client = client_for(create_app(tmp_path))
    first = client.post(URL, params=Q, json=body(["a", 1, True])).json()
    second = client.post(URL, params=Q, json=body(["b", 2, None], ["c", 3, False])).json()
    assert "tableRange" not in first and first["updates"]["updatedRange"] == "Leads!A1:C1"
    assert second["tableRange"] == "Leads!A1:C1"
    assert second["updates"] == {
        "spreadsheetId": "demo-leads",
        "updatedRange": "Leads!A2:C3",
        "updatedRows": 2,
        "updatedColumns": 3,
        "updatedCells": 6,
        "updatedData": {
            "range": "Leads!A2:C3",
            "majorDimension": "ROWS",
            "values": [["b", "2", ""], ["c", "3", "FALSE"]],
        },
    }
    rows = list(csv.reader((tmp_path / "demo-leads__Leads.csv").open()))
    assert rows == [["a", "1", "TRUE"], ["b", "2", ""], ["c", "3", "FALSE"]]
    assert keys(second) == keys(json.loads(SHAPE.read_text()))


def test_values_are_echoed_only_when_asked(tmp_path):
    client = client_for(create_app(tmp_path))
    reply = client.post(URL, params={"valueInputOption": "RAW"}, json=body(["x"])).json()
    assert "updatedData" not in reply["updates"]


def test_errors_use_the_google_error_shape(tmp_path):
    client = client_for(create_app(tmp_path))
    no_option = client.post(URL, json=body(["x"]))
    assert no_option.status_code == 400
    assert no_option.json()["error"]["status"] == "INVALID_ARGUMENT"
    assert client.post(URL, params=Q, json={"values": []}).status_code == 400
    bad_range = "/v4/spreadsheets/demo-leads/values/Le ads!A1:append"
    assert client.post(bad_range, params=Q, json=body(["x"])).status_code == 400
    assert client.post(URL.replace(":append", ":clear"), params=Q, json={}).status_code == 404
    assert not list(tmp_path.glob("*.csv"))


def test_get_returns_the_whole_sheet(tmp_path):
    client = client_for(create_app(tmp_path))
    client.post(URL, params=Q, json=body(["a", "b"]))
    got = client.get("/v4/spreadsheets/demo-leads/values/Leads").json()
    assert got == {"range": "Leads", "majorDimension": "ROWS", "values": [["a", "b"]]}


def test_column_letters():
    assert [column_letter(n) for n in (1, 8, 26, 27, 52, 703)] == ["A", "H", "Z", "AA", "AZ", "AAA"]
