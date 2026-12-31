"""Load the same sibling modules as the Lambda runtime, without AWS access."""
import sys
import types
from pathlib import Path

LAMBDA_DIR = Path(__file__).parent / "lambda"
sys.path.insert(0, str(LAMBDA_DIR))
sys.modules.setdefault("boto3", types.SimpleNamespace(resource=lambda _name: None))

import app
import groups
import leaderboards
import league
import predictions
import profiles
import scoring
import storage
import win_totals
