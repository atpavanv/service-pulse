"""Internal subprocess entry point for deadline-isolated HTTP checks."""
import json
import sys
from dataclasses import asdict

from .config import Endpoint
from .probe import check


def main():
    endpoint = Endpoint(**json.load(sys.stdin))
    print(json.dumps(asdict(check(endpoint))))


if __name__ == "__main__":
    main()
