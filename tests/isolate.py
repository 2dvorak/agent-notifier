"""Import first in every test module: keeps tests away from the real state directory."""
import atexit
import os
from pathlib import Path
import shutil
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
_state = tempfile.mkdtemp(prefix="agent-notifier-test-")
atexit.register(shutil.rmtree, _state, ignore_errors=True)
os.environ["AGENT_NOTIFIER_HOME"] = _state
sys.path.insert(0, str(ROOT / "scripts"))
