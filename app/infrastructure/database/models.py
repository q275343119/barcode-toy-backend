from datetime import UTC, datetime

from sqlalchemy import BigInteger, Boolean, CheckConstraint, DateTime, String
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.domain.product import BarcodeType, PendingBarcode, Product, Status


class Base(DeclarativeBase):
    pass


class PendingBarcodeRow(Base):
    __tablename__ = "pending_barcodes"

    barcode: Mapped[str] = mapped_column(String(64), primary_key=True)
    last_scanned_at: Mapped[datetime] = mapped_column(DateTime)
    ignored: Mapped[bool] = mapped_column(Boolean)

    def to_domain(self) -> PendingBarcode:
        return PendingBarcode(
            self.barcode, self.last_scanned_at.replace(tzinfo=UTC), self.ignored
        )


class ProductRow(Base):
    __tablename__ = "products"
    __table_args__ = (
        CheckConstraint("price_minor >= 0", name="price_nonnegative"),
        CheckConstraint("currency = 'CNY'", name="currency_cny"),
        CheckConstraint("status IN ('active', 'inactive')", name="status_valid"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    barcode: Mapped[str] = mapped_column(String(64), unique=True)
    barcode_type: Mapped[BarcodeType] = mapped_column(String(20))
    name: Mapped[str] = mapped_column(String(100))
    price_minor: Mapped[int] = mapped_column(BigInteger)
    currency: Mapped[str] = mapped_column(String(3))
    status: Mapped[Status] = mapped_column(String(20))
    custom_speech_text: Mapped[str | None] = mapped_column(String(200))
    voice: Mapped[str | None] = mapped_column(String(50))
    source: Mapped[str] = mapped_column(String(30))
    created_at: Mapped[datetime] = mapped_column(DateTime)
    updated_at: Mapped[datetime] = mapped_column(DateTime)

    def to_domain(self) -> Product:
        return Product(
            self.barcode,
            self.barcode_type,
            self.name,
            self.price_minor,
            "CNY",
            self.status,
            self.custom_speech_text,
            self.voice,
            self.source,
            self.created_at.replace(tzinfo=UTC),
            self.updated_at.replace(tzinfo=UTC),
        )
