import json
from typing import Literal, Any, Dict, Union, Optional
from pydantic import BaseModel, Field, field_validator

# Every type the queue actually carries. "clock" was missing: ts_queue.py
# enqueues clock punches for write-back and sync_runner has handled them since,
# but because TransactionResponse validates on the way OUT, a single queued
# punch made GET /api/queue raise a 500 — so the console's queue page broke
# entirely the moment anyone clocked in. Keep this in step with the branches in
# sync_runner._write_one.
TransactionType = Literal[
    "requisition", "receiving", "mto", "inventory", "timesheet", "clock",
]

MAX_PAYLOAD_CHARS = 1_000_000   # a real requisition or count is a few KB; this only stops a flood


class TransactionCreate(BaseModel):
    transaction_type: TransactionType
    employee_name: str = Field(..., min_length=1, max_length=100)
    payload: Union[Dict[str, Any], list, str]
    client_txn_id: Optional[str] = Field(default=None, max_length=100)
    # Inventory counts only: keep it as a draft to review (and submit later) instead of sending it to Access now.
    hold: bool = False

    @field_validator('payload')
    @classmethod
    def payload_to_string(cls, v: Any) -> Any:
        # If payload is passed as dict/list, it's valid. If passed as JSON string, test if valid JSON.
        if len(v if isinstance(v, str) else json.dumps(v)) > MAX_PAYLOAD_CHARS:
            raise ValueError("payload is too large")
        if isinstance(v, str):
            try:
                json.loads(v)
            except Exception:
                raise ValueError("payload string must be valid JSON")
        return v

class TransactionResponse(BaseModel):
    id: int
    transaction_type: TransactionType
    payload: Any
    employee_name: str
    created_at: str
    synced: bool
    synced_at: Optional[str] = None
    client_txn_id: Optional[str] = None
    status: str = "pending"
    attempts: int = 0
    last_error: Optional[str] = None
    last_attempt_at: Optional[str] = None

class TransactionUpdate(BaseModel):
    """Partial edit of a not-yet-synced queue row (dashboard bad-data fix)."""
    transaction_type: Optional[TransactionType] = None
    employee_name: Optional[str] = Field(default=None, min_length=1)
    payload: Optional[Union[Dict[str, Any], list, str]] = None

class HeartbeatRequest(BaseModel):
    employee_name: str = Field(..., min_length=1, max_length=100)

class AutoSyncSettings(BaseModel):
    enabled: bool
    interval_seconds: int = Field(..., ge=5, le=3600)


class AppUrlSetting(BaseModel):
    """The base URL worker phones open (and the onboarding QR encodes)."""
    app_url: str = Field(..., description="e.g. http://192.168.1.50:8000")

    @field_validator("app_url")
    @classmethod
    def _valid_lan_url(cls, v: str) -> str:
        v = v.strip().rstrip("/")
        if not (v.startswith("http://") or v.startswith("https://")):
            raise ValueError("must start with http:// or https://")
        low = v.lower()
        if "localhost" in low or "127.0.0.1" in low:
            raise ValueError("use the PC's LAN IP or hostname, not localhost")
        return v
