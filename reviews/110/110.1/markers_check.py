"""Exercise the marker check with two empty API responses. Run with and without -O."""

import json
import runpy
import sys
import tempfile
from pathlib import Path
from unittest.mock import Mock

main = runpy.run_path("acceptance/markers.py")["main"]
smoke = main.__globals__["smoke"]
smoke.login = Mock()
smoke.get = Mock()
smoke.get.return_value.json.return_value = []
with tempfile.TemporaryDirectory() as d:
    path = Path(d) / "markers.json"
    path.write_text(
        json.dumps({"alice": {"id": 1, "title": "A"}, "bob": {"id": 2, "title": "B"}})
    )
    sys.argv = ["markers.py", "check", str(path), "synthetic"]
    main()
