import json
import logging
import re
from contextvars import ContextVar
from datetime import UTC, datetime

_STANDARD = set(vars(logging.makeLogRecord({}))) | {
    "message",
    "asctime",
    "taskName",
    "color_message",
}
# Postgres quotes the row that it refused, which can hold prompts and answers.
_ROW = re.compile(r"^(?:DETAIL|CONTEXT): .*?(?=^\[SQL: |^The above exception |\Z)", re.M | re.S)

# The request that the work being logged belongs to, also when that goes on in the background.
request_id: ContextVar[str | None] = ContextVar("request_id", default=None)


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "time": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            **({"request_id": current} if (current := request_id.get()) else {}),
            **{k: v for k, v in vars(record).items() if k not in _STANDARD},
        }
        if record.exc_info:
            entry["exception"] = _ROW.sub("", self.formatException(record.exc_info))
        return json.dumps(entry, default=str)


def configure_logging(level: str) -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    logging.basicConfig(level=level, handlers=[handler], force=True)
    # RequestGuard writes the access log.
    logging.getLogger("uvicorn.access").disabled = True
    # These log addresses, which can hold what a model sent to a tool, and prompts when debugging.
    for name in ("httpx", "httpcore", "httpx2", "httpcore2", "anthropic"):
        logging.getLogger(name).setLevel(logging.WARNING)
