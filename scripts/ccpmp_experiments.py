"""Run the 2026H1 CCpMP pilot or the complete grid (--full), replacing previous results"""

import sys
import argparse

from pathlib import Path


P_ROOT = Path(__file__).resolve().parents[1]

if str(P_ROOT) not in sys.path:
    sys.path.insert(0, str(P_ROOT))


from src.ccpmp_experiments import run_experiments


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)

    parser.add_argument(
        "--full",

        action="store_true"                                 ,
        help  ="Run all station counts (pilot uses p=[0-1])",
    )
    parser.add_argument(
        "--output",

        type   =Path              ,
        default=P_ROOT / "results",
        help   ="Flow directory (default: results/). Custom directories also contain metrics/ and metadata/.",
    )

    args = parser.parse_args()

    run_experiments(args.output, full=args.full)


if __name__ == "__main__":
    main()
