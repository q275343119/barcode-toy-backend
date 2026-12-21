from typing import Protocol

from app.core.errors import AppError
from app.domain.product import Product


class Products(Protocol):
    async def get(self, barcode: str) -> Product | None: ...


async def find_product(
    products: Products, barcode: str, *, admin: bool = False
) -> Product:
    product = await products.get(barcode)
    if product is None:
        raise AppError(404, "product_not_found", "Product was not found")
    if product.status == "inactive" and not admin:
        raise AppError(404, "product_inactive", "Product is inactive")
    return product
