#!/usr/bin/env python3
"""Register the Muse custom connector without installing line-mcp first.

Equivalent to `line-mcp setup-muse [--dir DIR] [--force]`: writes
connector.yaml + CONNECTOR.md into
~/workspace/custom-connectors/custom.line/ idempotently, refusing to
overwrite differing files unless --force is given.
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from line_mcp.muse_connector import setup_muse_connector  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dir", default=None, help="connector directory")
    parser.add_argument("--force", action="store_true",
                        help="overwrite registration files that differ")
    args = parser.parse_args()
    try:
        for line in setup_muse_connector(args.dir, force=args.force):
            print(line)
    except RuntimeError as exc:
        print(f"[FAIL] {exc}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
