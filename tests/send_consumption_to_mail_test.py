import unittest

from iec_api.models.remote_reading import RemoteReadingResponse
from iec_api.models.send_consumption_to_mail import SendConsumptionReportToMailRequest

# meterList item as returned by RemoteReading (MONTHLY resolution), shortened
METER_LIST_ITEM = {
    "meterKind": 1,
    "reportResultStatus": 0,
    "meterSerial": "123456",
    "meterCode": "503",
    "futureConsumptionInfo": {
        "currentDate": "2026-11-29",
        "futureConsumption": 500.495,
        "futureBackStream": 0,
        "multiplierFactor": 1,
        "totalImport": 11345.864,
        "totalExport": 0,
        "totalImportDate": "2026-11-29",
    },
    "startDate": "2026-11-01",
    "endDate": "2026-11-29",
    "numberOfPeriodAggregated": 29,
    "totalConsumptionForPeriod": 307.293,
    "totalBackStreamForPeriod": 0,
    "totalImport": 11345.864,
    "totalExport": 0,
    "totalImportDateForPeriod": "2026-11-29",
    "statusForPeriod": 0,
    "meterStartDate": "2024-07-25",
    "reportResultStatusText": "OK",
    "periodConsumptions": [
        {"interval": "2026-10-31T22:00:00+00:00", "consumption": 11.807, "backStream": 0, "status": 1024},
        {"interval": "2026-11-01T22:00:00+00:00", "consumption": 6.822, "backStream": 0, "status": 1024},
    ],
}


class SendConsumptionReportToMailRequestTest(unittest.TestCase):
    def test_serializes_meter_list_with_api_field_names(self):
        meter_list = RemoteReadingResponse.from_dict({"reportStatus": 0, "meterList": [METER_LIST_ITEM]}).meter_list

        request = SendConsumptionReportToMailRequest(
            email_address="user@example.com", contract_number="1234567", smart_meter_list=meter_list
        ).to_dict()

        self.assertEqual(request["emailAddress"], "user@example.com")
        self.assertEqual(request["contractNumber"], "1234567")
        meter = request["SmartMeterList"][0]
        for key, value in METER_LIST_ITEM.items():
            if key in ("futureConsumptionInfo", "periodConsumptions"):
                continue
            self.assertEqual(meter[key], value, key)
        self.assertEqual(meter["futureConsumptionInfo"]["totalImport"], 11345.864)
        consumption = meter["periodConsumptions"][0]
        self.assertEqual(consumption["consumption"], 11.807)
        self.assertEqual(consumption["backStream"], 0)
        self.assertEqual(consumption["status"], 1024)


if __name__ == "__main__":
    unittest.main()
