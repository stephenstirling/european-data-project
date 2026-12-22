import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for part in ("api", "fetcher"):
    sys.path.insert(0, os.path.join(ROOT, part))
