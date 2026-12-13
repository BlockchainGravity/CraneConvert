"""Console entry for the packaged build: runs the yt-dlp CLI (used for fallback downloads)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from craneconvert import updater  # noqa: E402

updater.activate()

import yt_dlp  # noqa: E402

sys.exit(yt_dlp.main())
