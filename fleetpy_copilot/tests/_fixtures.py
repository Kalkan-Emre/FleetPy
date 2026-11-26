"""tests/_fixtures.py — backward-compatible re-export.

The canonical fixtures now live in ``fleetpy_copilot.eval._fixtures`` so that shipped
eval code never imports the tests package (the dependency runs tests -> eval, not the
reverse). This shim keeps the long-standing ``from fleetpy_copilot.tests import
_fixtures`` import path working for the test suite.
"""
from fleetpy_copilot.eval._fixtures import *  # noqa: F401,F403
from fleetpy_copilot.eval._fixtures import (  # noqa: F401  explicit re-export of the non-_ names
    REPO_ROOT,
    EXAMPLE,
    MODULE_TESTS,
    list_rows,
    n_rows,
    load_merged,
    all_config_rows,
    CLEAN_ACCEPT_PAIRS,
    ALL_ROWS_CLEAN_PAIRS,
    SOLVER_FREE_DRYRUN_PAIRS,
    KNOWN_VOCAB_GAP_PAIRS,
    GUROBI_PAIRS,
    EXAMPLE_RQ_FILES,
)
