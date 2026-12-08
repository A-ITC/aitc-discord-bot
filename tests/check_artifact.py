"""Inspect a real built ZIP without loading Linux binaries on Windows."""
import ast
from email.parser import BytesParser
from pathlib import PurePosixPath
import struct
import sys
import zipfile


def check(path):
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        for required in ("command_intake_handler.py", "command_worker_handler.py", "gatcha_scheduler_handler.py",
                         "discord_bot/commands/strategy.py", "discord_bot/commands/context.py",
                         "discord_bot/commands/dispatcher.py", "discord_bot/commands/branch_strategy.py",
                         "discord_bot/commands/ping_strategy.py", "discord_bot/commands/messages.py",
                         *(f"discord_bot/gatcha/strategies/{name}_strategy.py" for name in (
                             "gatcha", "gatcha_leaf", "gatcha_draw", "gatcha_channel_group",
                             "gatcha_channel_add", "gatcha_channel_remove", "gatcha_timer_group",
                             "gatcha_timer_config", "gatcha_timer_remove", "gatcha_register", "gatcha_remove"))):
            assert required in names, f"Missing ZIP entry: {required}"
        native = []
        versions = {}
        for name in names:
            parts = PurePosixPath(name).parts
            assert not name.startswith("/") and ".." not in parts and "\\" not in name, name
            assert not name.endswith((".pyd", ".dll", ".pyc")), name
            if name.endswith(".so"):
                header = archive.read(name)[:20]
                assert header[:5] == b"\x7fELF\x02" and header[5] == 1, name
                assert struct.unpack_from("<H", header, 18)[0] == 183, f"not aarch64: {name}"
                native.append(name)
            elif name.endswith(".py"):
                ast.parse(archive.read(name), filename=name)
            elif name.endswith(".dist-info/METADATA"):
                metadata = BytesParser().parsebytes(archive.read(name))
                versions[metadata["Name"].lower()] = metadata["Version"]
        assert native, "No native libraries found"
        assert versions == {"cryptography": "50.0.2", "cffi": "2.1.1", "pycparser": "3.12", "boto3": "1.44.12", "botocore": "1.44.12", "jmespath": "1.1.0", "s3transfer": "0.19.3", "python-dateutil": "2.9.0.post0", "six": "1.17.0", "urllib3": "2.8.0"}, versions
        print(f"Verified {len(names)} ZIP entries, {len(native)} Linux aarch64 libraries, pinned dependencies")


if __name__ == "__main__":
    check(sys.argv[1])
