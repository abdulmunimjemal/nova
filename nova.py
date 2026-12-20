#!/usr/bin/env python3
"""Nova's entry script: Nova.app's launcher runs `.venv/bin/python nova.py`. Everything else is in novakit/
(novakit/app/main.py starts Nova). This file holds no state, so `import nova` never makes a second copy of
Nova's modules."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from novakit.app.main import main  # noqa: E402

if __name__ == "__main__":
    main()
