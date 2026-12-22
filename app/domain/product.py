import re
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

BarcodeType = Literal["ean8", "upca", "ean13", "custom"]
Status = Literal["active", "inactive"]
MAX_PRICE = 2**63 - 1


def clean_barcode(value: str) -> str:
    value = value.strip()
    if not re.fullmatch(r"[ -~]{1,64}", value):
        raise ValueError("Barcode must contain 1 to 64 printable ASCII characters")
    return value


def classify_barcode(value: str) -> BarcodeType:
    types: dict[int, BarcodeType] = {8: "ean8", 12: "upca", 13: "ean13"}
    if not value.isascii() or not value.isdigit() or len(value) not in types:
        return "custom"
    checksum = sum(
        int(n) * (3 if i % 2 == 0 else 1) for i, n in enumerate(value[-2::-1])
    )
    return types[len(value)] if (checksum + int(value[-1])) % 10 == 0 else "custom"


@dataclass(frozen=True)
class Product:
    barcode: str
    barcode_type: BarcodeType
    name: str
    price_minor: int
    currency: Literal["CNY"]
    status: Status
    custom_speech_text: str | None
    voice: str | None
    source: str
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class PendingBarcode:
    barcode: str
    last_scanned_at: datetime
    ignored: bool
