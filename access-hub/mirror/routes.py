"""
mirror.routes — read endpoints the mobile app calls, served from the local
mirror instead of Google Sheets / Access directly.

    GET  /api/parts?include_discontinued=0
    GET  /api/projects?open_only=1
    GET  /api/parts/{cbf_part_no}/image
    GET  /api/mirror/health
    POST /api/mirror/refresh          (manual trigger; requires dashboard auth)

Response shapes match what the legacy backend returned so the frontend change
is only the base URL.
"""
from __future__ import annotations

import hashlib
import json

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response

import dashboard_auth
from mirror.images import image_resolver
from mirror.refresh import refresh_all
from mirror.store import mirror_store

router = APIRouter(tags=["mirror"])


# The parts list is ~1,470 rows / 283 KB and every caller wants all of it.
# Rebuilding and re-serialising that per request is the Hub's single most
# expensive read: measured on the shop's own data it holds ~85 ms alone but
# collapses to ~1.8 s at p50 / 7.7 req/s with 14 clients, while every other
# endpoint stays at 170-336 req/s. The Hub runs --workers 1 (the mirror and
# auto-sync loops are in-process singletons), so that serialisation is pure
# GIL-bound work blocking everything else.
#
# The data only changes when the mirror refreshes, so the payload is built
# once per refresh and reused, and an ETag lets repeat callers spend nothing
# at all. Keyed by refresh timestamp + row count, so a refresh invalidates it
# without any explicit cache busting.
_parts_cache: dict[bool, tuple[str, bytes]] = {}


def _parts_cache_key(fresh: dict) -> str:
    return f'{fresh.get("parts_last_refresh")}:{fresh.get("parts_count")}'


@router.get("/api/parts")
def get_parts(request: Request, include_discontinued: bool = Query(default=False)):
    store = mirror_store()
    fresh = store.freshness()
    if fresh["empty"]:
        raise HTTPException(status_code=503, detail="Parts mirror is empty — refresh pending.")

    etag = '"parts-%s-%s"' % (
        "all" if include_discontinued else "live",
        hashlib.sha1(_parts_cache_key(fresh).encode()).hexdigest()[:16],
    )

    # A caller that already has this exact list gets a 304 and no body.
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers={"ETag": etag, "Cache-Control": "no-cache"})

    cached = _parts_cache.get(include_discontinued)
    if cached is None or cached[0] != etag:
        out = []
        for p in store.get_parts():
            if p.get("discontinued") and not include_discontinued:
                continue
            out.append({
                "cbf_part_no": p["cbf_part_no"],
                "part_type": p.get("part_type", ""),
                "vendor": p.get("vendor", ""),
                "vendor_part_no": p.get("vendor_part_no", ""),
                "finish": p.get("finish", ""),
                "part_description": p.get("part_description", ""),
                "has_image": bool(p.get("has_image")),
            })
        cached = (etag, json.dumps(out).encode("utf-8"))
        _parts_cache[include_discontinued] = cached

    # "no-cache" means revalidate every time, not "don't store": the client
    # still asks, but the answer is a cheap 304 until the mirror refreshes.
    # A stale parts list on a shop floor is worse than one extra round trip.
    return Response(
        content=cached[1],
        media_type="application/json",
        headers={"ETag": cached[0], "Cache-Control": "no-cache"},
    )


@router.get("/api/projects")
def get_projects(open_only: bool = Query(default=True)):
    store = mirror_store()
    return [
        {
            "project_number": p["project_number"],
            "project_name": p.get("project_name", ""),
            "status": p.get("status", ""),
        }
        for p in store.get_projects(open_only=open_only)
    ]


@router.get("/api/parts/{cbf_part_no}/image")
def get_part_image(cbf_part_no: str, request: Request):
    result = image_resolver().resolve(cbf_part_no)
    if result is None:
        raise HTTPException(status_code=404, detail="No image for this part.")
    data, content_type, etag = result
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers={"ETag": etag})
    return Response(
        content=data,
        media_type=content_type,
        headers={
            "ETag": etag,
            "Cache-Control": "no-cache",         # ETag revalidation: a replaced picture shows at once, an unchanged one is a cheap 304
        },
    )


@router.get("/api/mirror/health")
def mirror_health():
    store = mirror_store()
    return {
        "freshness": store.freshness(),
        "duplicates_skipped": store.get_meta("parts_duplicates_skipped", 0),
        "last_refresh_result": store.get_meta("last_refresh_result"),
    }


@router.post("/api/mirror/refresh")
def mirror_refresh(_auth: dict = Depends(dashboard_auth.require_dashboard)):
    """
    Rebuilds the mirror from Access. Auth-gated: a refresh is a burst of reads
    against the live .accdb, so it must not be triggerable by anything on the
    LAN that can reach port 8000. The 10-minute background cycle is unaffected.
    """
    return refresh_all()
