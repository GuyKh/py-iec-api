from dataclasses import dataclass, field

from mashumaro import DataClassDictMixin, field_options
from mashumaro.config import BaseConfig

from iec_api.models.remote_reading import MeterReadingData

# POST https://iecapi.iec.co.il/api/Consumption/SendConsumptionReportToMail/{{contract_id}}
# {
#     "emailAddress": "user@example.com",
#     "SmartMeterList": [ <meterList items of the RemoteReading response, as returned> ],
#     "contractNumber": "{{contract_id}}"
# }
#
# SmartMeterList is the "meterList" of a RemoteReading response for the report period
# (the IEC website requests the current month with MONTHLY resolution); IEC builds the
# report file from that data.
#
# Response: true
#


@dataclass
class SendConsumptionReportToMailRequest(DataClassDictMixin):
    """
    Send Consumption Report To Mail Request dataclass.
    """

    email_address: str = field(metadata=field_options(alias="emailAddress"))
    contract_number: str = field(metadata=field_options(alias="contractNumber"))
    smart_meter_list: list[MeterReadingData] = field(
        default_factory=list, metadata=field_options(alias="SmartMeterList")
    )

    class Config(BaseConfig):
        serialize_by_alias = True
