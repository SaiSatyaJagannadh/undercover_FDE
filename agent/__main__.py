"""Work one claim: `uv run -m agent CLM-1001`."""

import sys

from agent.main import work_claim


def main(args: list[str]) -> None:
    print(work_claim(args[0]))


if __name__ == "__main__":
    main(sys.argv[1:])
