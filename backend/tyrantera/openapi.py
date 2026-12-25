"""Print the OpenAPI document. The frontend generates its API types from it."""

import json

from tyrantera.app import create_app
from tyrantera.core.config import Settings

if __name__ == "__main__":
    print(json.dumps(create_app(Settings(_env_file=None)).openapi(), indent=2, sort_keys=True))
