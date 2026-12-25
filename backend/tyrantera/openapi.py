"""Write the OpenAPI document to a file, or print it. The frontend's API types come from it.

Prefer the file: Windows PowerShell's `>` writes UTF-16, which the type generator cannot read.
"""

import json
import sys
from pathlib import Path

from tyrantera.app import create_app
from tyrantera.core.config import Settings

if __name__ == "__main__":
    document = json.dumps(create_app(Settings(_env_file=None)).openapi(), indent=2, sort_keys=True)
    if len(sys.argv) > 1:
        Path(sys.argv[1]).write_text(document + "\n", encoding="utf-8", newline="\n")
    else:
        print(document)
