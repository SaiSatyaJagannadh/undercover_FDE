"""Work one claim: uv run -m agent CLM-1001.

Dispatches of the whole queue start from the dashboard's queue page.
"""

import sys

from dotenv import load_dotenv

from agent.main import work_claim


def main(args: list[str]) -> None:
    if not args:
        print("Usage: uv run -m agent CLM-1001. Start a dispatch from the dashboard.")
        return
    print(work_claim(args[0], None))


if __name__ == "__main__":
    load_dotenv(override=True)
    main(sys.argv[1:])
