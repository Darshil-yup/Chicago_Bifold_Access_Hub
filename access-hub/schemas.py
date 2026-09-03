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

class HeartbeatRequest(BaseModel):
    employee_name: str = Field(..., min_length=1)
