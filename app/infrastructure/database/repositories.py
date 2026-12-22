from datetime import UTC, datetime

from sqlalchemy import DateTime, delete, false, func, literal, or_, select, update
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from app.core.errors import AppError
from app.domain.product import PendingBarcode, Product, classify_barcode
from app.infrastructure.database.models import PendingBarcodeRow, ProductRow


class ProductRepository:
    def __init__(self, engine: AsyncEngine) -> None:
        self.sessions = async_sessionmaker(engine, expire_on_commit=False)

    async def get(self, barcode: str) -> Product | None:
        async with self.sessions() as session:
            row = await session.scalar(
                select(ProductRow).where(ProductRow.barcode == barcode)
            )
            return row.to_domain() if row else None

    async def create(self, values: dict[str, object]) -> Product:
        now = datetime.now(UTC)
        row = ProductRow(
            **values,
            barcode_type=classify_barcode(str(values["barcode"])),
            source="manual",
            created_at=now,
            updated_at=now,
        )
        try:
            async with self.sessions.begin() as session:
                session.add(row)
                await session.flush()
                await session.execute(
                    delete(PendingBarcodeRow).where(
                        PendingBarcodeRow.barcode == row.barcode
                    )
                )
        except IntegrityError as exc:
            if "products.barcode" in str(exc.orig):
                raise AppError(
                    409, "barcode_conflict", "Barcode already exists"
                ) from exc
            raise
        return row.to_domain()

    async def list_products(self, query: str) -> list[Product]:
        statement = select(ProductRow).order_by(
            ProductRow.status, ProductRow.updated_at.desc(), ProductRow.barcode
        )
        if query:
            statement = statement.where(
                or_(
                    ProductRow.name.icontains(query, autoescape=True),
                    ProductRow.barcode.icontains(query, autoescape=True),
                )
            )
        async with self.sessions() as session:
            return [row.to_domain() for row in await session.scalars(statement)]

    async def record_unknown_scan(self, barcode: str) -> None:
        product_exists = (
            select(ProductRow.id).where(ProductRow.barcode == barcode).exists()
        )
        # Keep the existence check in the write statement to serialize with product creation.
        scan = insert(PendingBarcodeRow).from_select(
            ["barcode", "last_scanned_at", "ignored"],
            select(
                literal(barcode), literal(datetime.now(UTC), DateTime()), false()
            ).where(~product_exists),
        )
        async with self.sessions.begin() as session:
            await session.execute(
                scan.on_conflict_do_update(
                    index_elements=[PendingBarcodeRow.barcode],
                    set_={
                        "last_scanned_at": func.max(
                            PendingBarcodeRow.last_scanned_at,
                            scan.excluded.last_scanned_at,
                        )
                    },
                )
            )

    async def list_pending_barcodes(self) -> list[PendingBarcode]:
        statement = select(PendingBarcodeRow).order_by(
            PendingBarcodeRow.ignored,
            PendingBarcodeRow.last_scanned_at.desc(),
            PendingBarcodeRow.barcode,
        )
        async with self.sessions() as session:
            return [row.to_domain() for row in await session.scalars(statement)]

    async def set_barcode_ignored(
        self, barcode: str, ignored: bool
    ) -> PendingBarcode | None:
        async with self.sessions.begin() as session:
            row = await session.scalar(
                update(PendingBarcodeRow)
                .where(PendingBarcodeRow.barcode == barcode)
                .values(ignored=ignored)
                .returning(PendingBarcodeRow)
            )
            return row.to_domain() if row else None

    async def patch(self, barcode: str, values: dict[str, object]) -> Product | None:
        if not values:
            return await self.get(barcode)
        async with self.sessions.begin() as session:
            row = await session.scalar(
                update(ProductRow)
                .where(ProductRow.barcode == barcode)
                .values(**values, updated_at=datetime.now(UTC))
                .returning(ProductRow)
            )
            return row.to_domain() if row else None
