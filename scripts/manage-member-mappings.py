# /// script
# requires-python = ">=3.13"
# dependencies = [
#     "boto3[crt]==1.44.12",
#     "botocore==1.44.12",
# ]
# ///
"""Validate/import the bot's master mappings, or remove one Discord mapping."""

import argparse
import csv
from pathlib import Path
import sys

from botocore.exceptions import MissingDependencyException

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lambda"))
from domain.value_objects.member_mapping import MemberMapping


def read_mappings(path):
    mappings, seen = [], set()
    with Path(path).open(encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source)
        fields = reader.fieldnames or []
        if len(fields) != len(set(fields)):
            raise ValueError("CSV has duplicate column names")
        if "discordId" not in fields or not ({"memberId", "id"} & set(fields)):
            raise ValueError("CSV requires memberId (or id) and discordId columns")
        for number, row in enumerate(reader, 2):
            if (row.get("ignore") or "").strip().lower() == "true":
                continue
            if None in row:
                raise ValueError(f"CSV row {number} has too many fields")
            discord_ids = [
                (row.get(column) or "").strip()
                for column in ("discordId", "discordId2")
            ]
            if not any(discord_ids):
                continue
            member_id = (row.get("memberId") or row.get("id") or "").strip()
            if (
                row.get("memberId")
                and row.get("id")
                and row["memberId"].strip() != row["id"].strip()
            ):
                raise ValueError(f"CSV row {number}: memberId and id disagree")
            for discord_id in discord_ids:
                if not discord_id:
                    continue
                try:
                    mapping = MemberMapping(discord_id=discord_id, member_id=member_id)
                except ValueError as error:
                    raise ValueError(f"CSV row {number}: {error}") from None
                if discord_id in seen:
                    raise ValueError(f"CSV row {number}: duplicate discordId")
                seen.add(discord_id)
                mappings.append(mapping)
    if not mappings:
        raise ValueError("CSV contains no Discord member mappings")
    return mappings


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--csv", type=Path)
    mode.add_argument("--delete-discord-id")
    parser.add_argument("--table-name", required=True)
    parser.add_argument("--profile", required=True)
    parser.add_argument("--region", required=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    mappings = read_mappings(args.csv) if args.csv is not None else []
    if args.delete_discord_id is not None:
        MemberMapping.validate_discord_id(args.delete_discord_id)
    operation = (
        f"upsert {len(mappings)} mappings"
        if args.csv is not None
        else "delete one mapping"
    )
    print(
        f"Table={args.table_name} Region={args.region} Profile={args.profile}: {operation}"
    )
    if not args.apply:
        print("Validation complete. No writes. Add --apply to apply this operation.")
        return
    import boto3
    from botocore.config import Config
    from adapters.outbound.dynamodb.member_mapping_repository import (
        MemberMappingRepository,
    )

    session = boto3.Session(profile_name=args.profile, region_name=args.region)
    table = session.resource(
        "dynamodb",
        config=Config(
            connect_timeout=2, read_timeout=5, retries={"total_max_attempts": 3}
        ),
    ).Table(args.table_name)
    repository = MemberMappingRepository(table=table)
    if args.csv is not None:
        for mapping in mappings:
            repository.save(mapping)
    else:
        repository.delete(args.delete_discord_id)
    print("Applied.")


def cli(argv=None):
    try:
        main(argv)
    except MissingDependencyException:
        print(
            "Mapping operation failed: MissingDependencyException. AWS login credentials require "
            "AWS CRT (awscrt). Run this script with uv run and its boto3[crt] inline dependency.",
            file=sys.stderr,
        )
        return 1
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return 2
    except Exception as error:
        print(f"Mapping operation failed: {type(error).__name__}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(cli())
