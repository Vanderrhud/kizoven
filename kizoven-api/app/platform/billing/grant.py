"""Grant prepaid credits to an existing user from the operator CLI."""

import argparse

from app.platform.billing.store import BillingStore
from app.platform.config import get_settings


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--email", required=True)
    parser.add_argument("--credits", type=int, required=True)
    parser.add_argument("--reason", required=True)
    args = parser.parse_args(argv)
    if args.credits <= 0:
        parser.error("--credits must be a positive integer")
    reason = args.reason.strip()
    if not reason:
        parser.error("--reason must not be empty")
    try:
        entry = BillingStore(get_settings().database_url).grant_by_email(args.email, args.credits, reason)
    except ValueError as exc:
        parser.error(str(exc))
    print(f"Granted {entry['amount']} credits. Balance is {entry['balance_after']}.")


if __name__ == "__main__":
    main()
