"""onelook: seal a blind test set, record the one run made against it, and
check later whether a published number still corresponds to that code and
that data.

The library mirrors the command line::

    from onelook import Ledger, seal, record_run, status

    ledger = Ledger.load("onelook.json", create=True)
    seal(ledger, "blind", ["blind.csv"], note="written by a colleague")
    ledger.set_engine(["src"])
    ledger.save()
    record_run(ledger, "blind", ["python", "evaluate.py"], metrics_file="metrics.json")
    status(ledger).ok

Scoring helpers are in :mod:`onelook.metrics`.
"""

__version__ = "0.1.0"

from ._errors import OnelookError
from .hashing import DEFAULT_IGNORE, Fingerprint, combine, expand, fingerprint, hash_file
from .ledger import (
    Ledger,
    RunResult,
    SealResult,
    SetCheck,
    SetStatus,
    Status,
    check_ledger,
    check_set,
    fingerprint_config,
    record_run,
    seal,
    set_status,
    status,
)
from .reporting import render_markdown, report
from .verification import Verification, verify

__all__ = [
    "DEFAULT_IGNORE",
    "Fingerprint",
    "Ledger",
    "OnelookError",
    "RunResult",
    "SealResult",
    "SetCheck",
    "SetStatus",
    "Status",
    "Verification",
    "check_ledger",
    "check_set",
    "combine",
    "expand",
    "fingerprint",
    "fingerprint_config",
    "hash_file",
    "record_run",
    "render_markdown",
    "report",
    "seal",
    "set_status",
    "status",
    "verify",
    "__version__",
]
