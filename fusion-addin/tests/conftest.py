"""Make the add-in's pure modules importable as ``ScrewceusBridge.bridge.*``.

``fusion-addin`` goes on ``sys.path`` so ``ScrewceusBridge`` imports as a namespace package;
that never runs ``ScrewceusBridge.py`` (which needs Fusion's ``adsk``).
"""

import sys
from pathlib import Path

ADDIN_ROOT = Path(__file__).resolve().parent.parent
if str(ADDIN_ROOT) not in sys.path:
    sys.path.insert(0, str(ADDIN_ROOT))
