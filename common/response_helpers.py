from datetime import date, datetime
from decimal import Decimal
import json
from typing import Any, Dict


def jsonDefault(valueObj: Any) -> Any:
    if isinstance(valueObj, datetime):
        return valueObj.isoformat()
    if isinstance(valueObj, date):
        return valueObj.isoformat()
    if isinstance(valueObj, Decimal):
        return float(valueObj)
    if isinstance(valueObj, memoryview):
        return bytes(valueObj).decode("utf-8", errors="replace")
    return str(valueObj)


def okResponse(payloadData: Any) -> Dict[str, Any]:
    return {
        "content": [
            {
                "type": "text",
                "text": json.dumps(payloadData, indent=2, default=jsonDefault),
            }
        ]
    }


def errorResponse(errorMessage: str) -> Dict[str, Any]:
    return {
        "content": [{"type": "text", "text": errorMessage}],
        "isError": True,
    }
