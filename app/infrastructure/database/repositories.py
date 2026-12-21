from datetime import UTC, datetime

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from app.core.errors import AppError
from app.domain.product import Product, classify_barcode
from app.infrastructure.database.models import ProductRow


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
        except IntegrityError as exc:
            if "products.barcode" in str(exc.orig):
                raise AppError(
                    409, "barcode_conflict", "Barcode already exists"
                ) from exc
            raise
        return row.to_domain()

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
