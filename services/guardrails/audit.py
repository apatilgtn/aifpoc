import json
import logging

_log = logging.getLogger("audit")


def audit_line(**fields) -> None:
    _log.info(json.dumps(fields, default=str, sort_keys=True))
