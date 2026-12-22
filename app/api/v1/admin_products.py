from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request

from app.api.dependencies import BarcodeParam, RepositoryDep, admin_auth
from app.application.product_service import find_product
from app.core.errors import AppError
from app.schemas import ErrorResponse, ProductAdmin, ProductCreate, ProductPatch

router = APIRouter(
    prefix="/api/v1/admin/products", tags=["admin"], dependencies=[Depends(admin_auth)]
)


@router.get("")
async def list_products(
    repo: RepositoryDep, q: Annotated[str, Query(max_length=100)] = ""
) -> list[ProductAdmin]:
    return [
        ProductAdmin.from_product(product)
        for product in await repo.list_products(q.strip())
    ]


@router.post(
    "",
    status_code=201,
    responses={409: {"model": ErrorResponse, "description": "Barcode already exists"}},
)
async def create_product(
    request: Request, payload: ProductCreate, repo: RepositoryDep
) -> ProductAdmin:
    request.state.barcode = payload.barcode
    product = await repo.create(payload.model_dump())
    return ProductAdmin.from_product(product)


@router.get(
    "/{barcode}",
    responses={404: {"model": ErrorResponse, "description": "Product not found"}},
)
async def read_product(barcode: BarcodeParam, repo: RepositoryDep) -> ProductAdmin:
    return ProductAdmin.from_product(await find_product(repo, barcode, admin=True))


@router.patch(
    "/{barcode}",
    responses={404: {"model": ErrorResponse, "description": "Product not found"}},
)
async def patch_product(
    barcode: BarcodeParam, payload: ProductPatch, repo: RepositoryDep
) -> ProductAdmin:
    product = await repo.patch(barcode, payload.model_dump(exclude_unset=True))
    if product is None:
        raise AppError(404, "product_not_found", "Product was not found")
    return ProductAdmin.from_product(product)
