"""
loadtest.py -- simulate N worker devices submitting transactions to a running Hub.

Measures /api/queue enqueue latency and error rate under concurrency, then
(optionally) times a full sync drain.

    # enqueue-only perf, 40 devices x 5 submits each, ~0.5s think time
    python tools/loadtest.py --url http://localhost:8000 --devices 40 --per-device 5

    # full pipeline: use real part/employee/project so rows actually sync,
    # then drain (needs the dashboard password)
    python tools/loadtest.py --url http://localhost:8000 --devices 10 --per-device 3 \
        --valid --employee Sunil --project 1 --part CBF-101GL-DB \
        --sync --password YOURPASS

Run this against a Hub started with a THROWAWAY DB_PATH -- it fills the queue.
Fake rows (default) land in needs_review and can be cleared from the dashboard.
"""
from __future__ import annotations

import argparse
import statistics
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed

import httpx


def _one_submit(client: httpx.Client, url: str, args, device: int, seq: int):
    if args.valid:
        payload = {
            "employee": args.employee,
            "project": args.project,
            "items": [{"part": args.part, "qty": 1}],
            "notes": "LOADTEST",
        }
        ttype = "requisition"
    else:
        payload = {
            "employee": f"LOADTEST_EMP_{device}",
            "project": "LOADTEST_PROJ",
            "items": [{"part": f"LOADTEST_PART_{device}_{seq}", "qty": 1}],
            "notes": "LOADTEST",
        }
        ttype = "mto"

    body = {
        "transaction_type": ttype,
        "employee_name": payload["employee"],
        "client_txn_id": str(uuid.uuid4()),
        "payload": payload,
    }
    t0 = time.perf_counter()
    try:
        r = client.post(f"{url}/api/queue", json=body, timeout=30)
        dt = (time.perf_counter() - t0) * 1000
        return (dt, r.status_code, None)
    except Exception as e:  # noqa: BLE001
        return ((time.perf_counter() - t0) * 1000, None, str(e))


def _device(url: str, args, device: int):
    out = []
    with httpx.Client() as client:
        for seq in range(args.per_device):
            out.append(_one_submit(client, url, args, device, seq))
            if args.think:
                time.sleep(args.think)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="Access Hub load test")
    ap.add_argument("--url", default="http://localhost:8000")
    ap.add_argument("--devices", type=int, default=40)
    ap.add_argument("--per-device", type=int, default=5)
    ap.add_argument("--think", type=float, default=0.5, help="seconds between a device's submits")
    ap.add_argument("--valid", action="store_true", help="use real part/employee/project so rows sync")
    ap.add_argument("--employee", default="Sunil")
    ap.add_argument("--project", default="1")
    ap.add_argument("--part", default="CBF-101GL-DB")
    ap.add_argument("--sync", action="store_true", help="POST /api/sync-all at the end and time it")
    ap.add_argument("--password", default="", help="dashboard password (for --sync)")
    args = ap.parse_args()

    total = args.devices * args.per_device
    print(f"-> {args.devices} devices x {args.per_device} submits = {total} to {args.url}")

    started = time.perf_counter()
    results: list[tuple] = []
    with ThreadPoolExecutor(max_workers=args.devices) as ex:
        futs = [ex.submit(_device, args.url, args, d) for d in range(args.devices)]
        for f in as_completed(futs):
            results.extend(f.result())
    wall = time.perf_counter() - started

    lat = sorted(dt for dt, code, err in results if code == 201 or code == 200)
    errs = [(code, err) for dt, code, err in results if not (code in (200, 201))]

    print("\n=== enqueue results ===")
    print(f"  ok:          {len(lat)}/{total}")
    print(f"  errors:      {len(errs)}")
    if errs[:5]:
        for code, err in errs[:5]:
            print(f"    - status={code} err={err}")
    if lat:
        print(f"  latency ms:  p50={lat[len(lat)//2]:.0f}  "
              f"p95={lat[int(len(lat)*0.95)-1]:.0f}  max={lat[-1]:.0f}  "
              f"mean={statistics.mean(lat):.0f}")
    print(f"  wall:        {wall:.1f}s  ({total/wall:.0f} submits/s)")

    if args.sync:
        print("\n=== drain ===")
        with httpx.Client() as client:
            if args.password:
                lr = client.post(f"{args.url}/dashboard/login",
                                 data={"password": args.password, "next": "/dashboard"},
                                 follow_redirects=False)
                client.cookies.update(lr.cookies)
            t0 = time.perf_counter()
            r = client.post(f"{args.url}/api/sync-all", headers={"Accept": "application/json"}, timeout=600)
            dt = time.perf_counter() - t0
            if r.status_code == 200:
                d = r.json()
                print(f"  processed={d['total_processed']} ok={d['succeeded']} "
                      f"failed={d['failed']} in {dt:.1f}s "
                      f"({d['total_processed']/dt:.1f}/s)" if dt else "")
            else:
                print(f"  sync-all HTTP {r.status_code}: {r.text[:200]}")

    return 1 if errs else 0


if __name__ == "__main__":
    raise SystemExit(main())
