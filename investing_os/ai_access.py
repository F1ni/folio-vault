"""Read and manage local grants shared by Account settings and the query CLI."""

from datetime import date, timedelta
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from .live_store import ACCOUNT_ID
from .paths import external_path


AGENTS = {"codex": "Codex", "antigravity": "Google Antigravity"}
DATA_SECTIONS = {
    "balances": "Balances and cash",
    "holdings": "Holdings",
    "allocation": "Sector and asset allocation",
    "performance": "Performance and risk",
    "gains": "Gains and losses",
    "daily": "Daily price movements",
    "activity": "Transactions and dividends",
}
GRANT_DAYS = 90
MAX_GRANT_BYTES = 32_768


def default_grant_path(database, recipient):
    if recipient not in AGENTS:
        raise ValueError("Unknown agent.")
    return external_path(database.parent) / f"grant-{recipient}.json"


def unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate grant keys.")
    return result


def read_grant(path, recipient):
    supplied = path.expanduser()
    if supplied.suffix != ".json" or supplied.is_symlink() or supplied.is_junction():
        raise ValueError("An external grant JSON file is required.")
    path = external_path(supplied)
    info = path.stat()
    if not path.is_file():
        raise ValueError("An external grant JSON file is required.")
    if os.name != "nt" and (info.st_uid != os.getuid() or info.st_mode & 0o077):
        raise ValueError("The grant must be owner-only.")
    with path.open("rb") as source:
        raw = source.read(MAX_GRANT_BYTES + 1)
    if len(raw) > MAX_GRANT_BYTES:
        raise ValueError("The grant exceeds the supported size.")
    grant = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique_object)
    if (not isinstance(grant, dict)
            or set(grant) != {"schema_version", "recipient", "purpose", "approved_until", "accounts"}
            or type(grant["schema_version"]) is not int or grant["schema_version"] != 1
            or grant["recipient"] != recipient or grant["purpose"] != "portfolio_education"
            or not isinstance(grant["approved_until"], str)
            or not isinstance(grant["accounts"], dict)):
        raise ValueError("Invalid processed-data grant.")
    expires = date.fromisoformat(grant["approved_until"])
    if expires.isoformat() != grant["approved_until"]:
        raise ValueError("The grant has an invalid date.")
    return grant["accounts"], expires


def valid_scope(account_id, sections):
    return (ACCOUNT_ID.fullmatch(account_id) and isinstance(sections, list) and bool(sections)
            and all(isinstance(section, str) for section in sections)
            and set(sections) <= DATA_SECTIONS.keys())


def agent_access(database, recipient, today):
    try:
        accounts, expires = read_grant(default_grant_path(database, recipient), recipient)
        if not accounts or not all(valid_scope(account_id, sections) for account_id, sections in accounts.items()):
            raise ValueError("Invalid account scope.")
    except FileNotFoundError:
        return {"status": "disabled"}
    except (OSError, ValueError, RuntimeError, RecursionError):
        return {"status": "unavailable"}
    return {"status": "expired" if expires < today else "enabled", "accounts": accounts, "expires": expires}


def enable_access(database, recipient, account_id, sections, today):
    selected = sorted(sections)
    if not valid_scope(account_id, selected):
        raise ValueError("Choose at least one supported data category.")
    path = default_grant_path(database, recipient)
    grant = {"schema_version": 1, "recipient": recipient, "purpose": "portfolio_education",
             "approved_until": (today + timedelta(days=GRANT_DAYS - 1)).isoformat(),
             "accounts": {account_id: selected}}
    staged = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, prefix=".grant-", delete=False) as output:
            staged = Path(output.name)
            json.dump(grant, output, indent=2)
            output.write("\n")
        os.replace(staged, path)
    finally:
        if staged is not None:
            staged.unlink(missing_ok=True)


def revoke_access(database, recipient):
    default_grant_path(database, recipient).unlink(missing_ok=True)
