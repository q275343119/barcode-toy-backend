from fastapi import APIRouter, Depends

from app.api.dependencies import BarcodeParam, RepositoryDep, admin_auth
from app.core.errors import AppError
from app.schemas import ErrorResponse, PendingBarcodePatch, PendingBarcodeView

router = APIRouter(
    prefix="/api/v1/admin/pending-barcodes",
    tags=["admin"],
    dependencies=[Depends(admin_auth)],
)


@router.get("")
async def list_pending_barcodes(repo: RepositoryDep) -> list[PendingBarcodeView]:
    return [
        PendingBarcodeView.model_validate(entry)
        for entry in await repo.list_pending_barcodes()
    ]


@router.patch(
    "/{barcode}",
    responses={
        404: {"model": ErrorResponse, "description": "Pending barcode not found"}
    },
)
async def patch_pending_barcode(
    barcode: BarcodeParam, payload: PendingBarcodePatch, repo: RepositoryDep
) -> PendingBarcodeView:
    entry = await repo.set_barcode_ignored(barcode, payload.ignored)
    if entry is None:
        raise AppError(
            404, "pending_barcode_not_found", "Pending barcode was not found"
        )
    return PendingBarcodeView.model_validate(entry)
