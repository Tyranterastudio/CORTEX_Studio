import base64
import binascii
import uuid
from datetime import datetime

from tyrantera.core.errors import Invalid


def encode_cursor(at: datetime, id_: uuid.UUID) -> str:
    return base64.urlsafe_b64encode(f"{at.isoformat()}|{id_}".encode()).decode()


def decode_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    try:
        at, id_ = base64.urlsafe_b64decode(cursor.encode()).decode().split("|")
        parsed = datetime.fromisoformat(at)
        if parsed.tzinfo is None:
            raise ValueError("cursor timestamp has no timezone")
        return parsed, uuid.UUID(id_)
    except (ValueError, binascii.Error) as exc:
        raise Invalid("The page cursor is not valid.", code="cursor_invalid") from exc
