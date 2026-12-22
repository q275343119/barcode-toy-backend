from datetime import datetime
from typing import Annotated, Literal, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    computed_field,
    model_validator,
)

from app.domain.product import MAX_PRICE, BarcodeType, Product, Status, clean_barcode
from app.domain.speech import SPEECH_LIMIT, speech_text

Barcode = Annotated[str, AfterValidator(clean_barcode)]
Name = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)
]
Prompt = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=SPEECH_LIMIT)
]
Voice = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50)
]
Price = Annotated[int, Field(strict=True, ge=0, le=MAX_PRICE)]


class TTSRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: Prompt


class ProductCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    barcode: Barcode
    name: Name
    price_minor: Price
    currency: Literal["CNY"] = "CNY"
    custom_speech_text: Prompt | None = None
    voice: Voice | None = None
    status: Status = "active"


class ProductPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Name | None = None
    price_minor: Price | None = None
    currency: Literal["CNY"] | None = None
    status: Status | None = None
    custom_speech_text: Prompt | None = None
    voice: Voice | None = None

    @model_validator(mode="after")
    def required_values(self) -> Self:
        for field in self.model_fields_set - {"voice", "custom_speech_text"}:
            if getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null")
        return self


class ProductLookup(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    barcode: str
    barcode_type: BarcodeType
    name: str
    price_minor: int
    currency: Literal["CNY"]
    status: Status
    speech_text: str

    @classmethod
    def from_product(cls, product: Product) -> Self:
        return cls.model_validate(
            {**vars(product), "speech_text": speech_text(product)}
        )


class ProductAdmin(ProductLookup):
    custom_speech_text: str | None
    voice: str | None
    source: str
    created_at: datetime
    updated_at: datetime

    @computed_field
    def price_yuan(self) -> str:
        yuan, cents = divmod(self.price_minor, 100)
        return f"{yuan}.{cents:02d}"


class PendingBarcodeView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    barcode: str
    last_scanned_at: datetime
    ignored: bool


class PendingBarcodePatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ignored: Annotated[bool, Field(strict=True)]


class ErrorInfo(BaseModel):
    code: str
    message: str
    request_id: str
    details: list[dict[str, object]] | None = None


class ErrorResponse(BaseModel):
    error: ErrorInfo
