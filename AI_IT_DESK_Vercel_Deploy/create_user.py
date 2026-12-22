import argparse
import getpass
from pathlib import Path

from dotenv import load_dotenv

from db import get_connection
from security import hash_password


DESKS = (
    "Hardware Support Desk",
    "Network Support Desk",
    "Mailing Support Desk",
    "ERP / SAP Support Desk",
    "General Support Desk",
)


def main() -> None:
    load_dotenv(Path(__file__).parent / ".env")
    parser = argparse.ArgumentParser(description="Provision an AI IT Desk support account.")
    parser.add_argument("--username", required=True, help="Unique staff login name.")
    parser.add_argument("--name", required=True, help="Staff member's display name.")
    parser.add_argument("--role", choices=("MANAGER", "TECHNICIAN"), required=True)
    parser.add_argument("--desk", choices=DESKS, help="Required for technicians.")
    args = parser.parse_args()

    if args.role == "TECHNICIAN" and not args.desk:
        parser.error("--desk is required for a technician account.")
    desk = args.desk or "Management"
    password = getpass.getpass("New password (minimum 12 characters): ")
    confirmation = getpass.getpass("Confirm password: ")
    if password != confirmation:
        parser.error("Passwords do not match.")

    password_hash = hash_password(password)
    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO support_users (username, full_name, password_hash, desk, role)
            VALUES (%s, %s, %s, %s, %s)
            """,
            (args.username.strip(), args.name.strip(), password_hash, desk, args.role),
        )
    print(f"Created {args.role.lower()} account '{args.username}'.")


if __name__ == "__main__":
    main()
