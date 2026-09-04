import json
from typing import Literal, Any, Dict, Union, Optional
from pydantic import BaseModel, Field, field_validator

TransactionType = Literal["requisition", "receiving", "mto", "inventory"]

class TransactionCreate(BaseModel):
    transaction_type: TransactionType
    employee_name: str = Field(..., min_length=1)
    payload: Union[Dict[str, Any], list, str]
    client_txn_id: Optional[str] = None

    @field_validator('payload')
    @classmethod
    def payload_to_string(cls, v: Any) -> Any:
        # If payload is passed as dict/list, it's valid. If passed as JSON string, test if valid JSON.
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
    employee_name: str = Field(..., min_length=1)

class AutoSyncSettings(BaseModel):
    enabled: bool
    interval_seconds: int = Field(..., ge=5, le=3600)
