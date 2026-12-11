"""Offline fixture tests; never invoke external APIs."""
import json
import unittest

from step09_1d4a_bus_api_probe import rows_from


class ProbeParsingTest(unittest.TestCase):
    def test_successful_location_xml(self):
        payload = b"<ServiceResult><msgBody><itemList><congetion>3</congetion><vehId>1</vehId><dataTm>2026-12-11 16:00:00</dataTm></itemList></msgBody></ServiceResult>"
        fmt, rows, _ = rows_from(payload)
        self.assertEqual(fmt, "xml")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["congetion"], "3")

    def test_molit_error_is_not_data_row(self):
        fmt, rows, _ = rows_from(json.dumps({"OpenAPI_ServiceResponse": {"error": "invalid"}}).encode())
        self.assertEqual((fmt, rows), ("json", []))

    def test_json_items(self):
        payload = {"response": {"body": {"items": {"item": [{"rte_id": "R1", "value": "5"}]}}}}
        fmt, rows, _ = rows_from(json.dumps(payload).encode())
        self.assertEqual(fmt, "json")
        self.assertEqual(rows, [{"rte_id": "R1", "value": "5"}])


if __name__ == "__main__":
    unittest.main()
