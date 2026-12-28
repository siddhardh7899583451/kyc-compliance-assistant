"""Command-line entry point for generating the deterministic specimen pack."""

import argparse
from pathlib import Path

from kyc_assistant.fixtures.generator import generate_dataset


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--out", type=Path, default=Path("data/specimens"))
    args = parser.parse_args()
    print(generate_dataset(args.out, args.seed))


if __name__ == "__main__":
    main()
