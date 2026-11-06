"""
Dashboard: upload the latest Employee Handbook (Timesheets > Handbook). Every worker's "Employee Handbook" link then shows it.
"""
from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse

import dashboard_auth
from Timesheet import handbook

logger = logging.getLogger("hub.handbook")

router = APIRouter(prefix="/api/dashboard/handbook", tags=["handbook"], dependencies=[Depends(dashboard_auth.require_dashboard)])


@router.get("")
def handbook_info():
    return handbook.info()


@router.get("/file")
def handbook_file():
    path = handbook.current_path()
    if path is None:
        raise HTTPException(status_code=404, detail="There is no handbook yet.")
    return FileResponse(path, media_type="application/pdf", headers={"Content-Disposition": 'inline; filename="Employee Handbook.pdf"',
                                                                  "Cache-Control": "no-store"})


@router.post("")
async def upload_handbook(request: Request):
    """The new handbook, as the raw PDF in the request body (the page sends the chosen file; the file name is in X-File-Name)."""
    data = await request.body()
    name = request.headers.get("x-file-name", "")
    try:
        res = handbook.save(data, name, by="Hub manager")
    except handbook.HandbookError as e:
        raise HTTPException(status_code=422, detail=str(e))
    logger.info("Employee Handbook replaced (%d bytes, from '%s')", len(data), name)
    return {"ok": True, **res}


@router.delete("")
def remove_uploaded_handbook():
    """Put back the handbook that ships with the Hub."""
    return {"ok": True, **handbook.remove()}
