"""Print the commands of a guide that are marked `<!-- fresh-install -->`, as one shell script.

The fresh-install workflow runs that script on an empty machine, so the guide itself is what gets tested.
Usage: python scripts/guide_commands.py docs/GETTING_STARTED.md
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

BLOCK = re.compile(r"<!-- fresh-install -->\n```bash\n(.*?)```", re.DOTALL)


def commands(markdown: str) -> str:
    blocks = BLOCK.findall(markdown)
    if len(blocks) != markdown.count("<!-- fresh-install -->") or not blocks:
        raise ValueError("every fresh-install mark must be followed by a bash block")
    return "set -eo pipefail\n" + "\n".join(blocks)


if __name__ == "__main__":
    print(commands(Path(sys.argv[1]).read_text(encoding="utf-8")))
