"""Generate a reviewable CloudFormation template; never contact AWS or deploy."""

import argparse
import copy
import json
from pathlib import Path

from cfnlint.decode import decode


def load_template(path):
    template, errors = decode(str(path))
    if errors:
        raise ValueError("Invalid CloudFormation template")
    return template


def migration_template(current, *, mode, bucket, key, previous=None):
    result = copy.deepcopy(current)
    if mode == "worker-first":
        properties = result["Resources"]["GatchaWorkerFunction"]["Properties"]
        properties["Handler"] = "adapters.inbound.command_worker_handler.lambda_handler"
    elif mode == "rollback-intake":
        if previous is None:
            raise ValueError("An earlier template is required for intake rollback")
        properties = result["Resources"]["InteractionsFunction"]["Properties"]
        properties["Handler"] = previous["Resources"]["InteractionsFunction"][
            "Properties"
        ]["Handler"]
    else:
        raise ValueError("Unknown migration mode")
    # Freeze the selected ZIP instead of resolving a previous Ref against new parameters.
    properties["Code"] = {"S3Bucket": bucket, "S3Key": key}
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--mode", choices=("worker-first", "rollback-intake"), required=True
    )
    parser.add_argument("--template", type=Path, required=True)
    parser.add_argument("--previous", type=Path)
    parser.add_argument("--bucket", required=True)
    parser.add_argument("--key", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = migration_template(
        load_template(args.template),
        mode=args.mode,
        bucket=args.bucket,
        key=args.key,
        previous=load_template(args.previous) if args.previous else None,
    )
    # Do not overwrite an existing review artifact.
    with args.output.open("x", encoding="utf-8") as output:
        json.dump(result, output, ensure_ascii=False, indent=2)
        output.write("\n")


if __name__ == "__main__":
    main()
