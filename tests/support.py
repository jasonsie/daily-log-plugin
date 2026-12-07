"""What the tests share: the repository root, and the skill's scripts on sys.path."""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / 'skills/daily-log/scripts'
sys.path.insert(0, str(SCRIPTS))
