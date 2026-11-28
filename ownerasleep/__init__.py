"""Path shim so `python -m ownerasleep` works from a bare clone.

The real package lives in src/ownerasleep (standard src layout). This shim
extends __path__ to point there, so no pip install or PYTHONPATH is needed:
clone, then run `python -m ownerasleep seed`.
"""

import os

__version__ = "0.1.0"
__path__ = [
    os.path.join(
        os.path.dirname(os.path.abspath(__file__)), os.pardir, "src", "ownerasleep"
    )
]
