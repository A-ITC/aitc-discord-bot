"""Inspect a real built ZIP without loading Linux binaries on Windows."""

import ast
import struct
import sys
import zipfile
from email.parser import BytesParser
from pathlib import PurePosixPath


def check(path):
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        for required in (
            "composition.py",
            "adapters/inbound/command_intake_handler.py",
            "adapters/inbound/command_worker_handler.py",
            "adapters/inbound/command_scheduler_handler.py",
            "adapters/inbound/discord/command_mapper.py",
            "adapters/inbound/sqs/worker_input.py",
            "domain/value_objects/discord_id.py",
            "ports/execution.py",
            "ports/delivery.py",
            "domain/value_objects/source_info.py",
            "adapters/outbound/discord/gateway.py",
            "adapters/inbound/sqs/scheduled_message.py",
            "application/services/command_executor.py",
            "domain/value_objects/command.py",
            "application/usecases/discord_slash_command_usecase.py",
            "application/usecases/discord_ping_usecase.py",
            "application/usecases/discord_modal_usecase.py",
            "application/usecases/command_scheduler_usecase.py",
            "application/dto/discord_ping_usecase_dto.py",
            "application/dto/discord_slash_command_usecase_dto.py",
            "application/dto/discord_modal_usecase_dto.py",
            "application/dto/command_scheduler_usecase_dto.py",
            "application/services/mail_command_service.py",
            "application/services/send_mail_service.py",
            "application/services/mail_destination.py",
            "domain/value_objects/mail.py",
            "ports/mail.py",
            "adapters/inbound/discord/mail.py",
            "adapters/outbound/discord/mail_gateway.py",
            "adapters/outbound/dynamodb/mail_repository.py",
            "adapters/inbound/discord/command_input.py",
            "domain/strategies/command_dispatcher.py",
            "domain/strategies/strategy.py",
            "domain/strategies/ping_strategy.py",
            "domain/strategies/zako_strategy.py",
            "domain/services/zako_rules.py",
            "domain/strategies/homeru_strategy.py",
            "domain/services/homeru_rules.py",
            "adapters/outbound/discord/presenters/zako_result.py",
            "image/zako/typeB/thumbnail.png",
            *(
                f"domain/strategies/{name}_strategy.py"
                for name in (
                    "gatcha_draw",
                    "gatcha_channel_add",
                    "gatcha_channel_remove",
                    "gatcha_timer_config",
                    "gatcha_timer_remove",
                    "gatcha_register",
                    "gatcha_remove",
                )
            ),
        ):
            assert required in names, f"Missing ZIP entry: {required}"
        images = [
            name
            for name in names
            if name.startswith("image/zako/typeA/")
            and PurePosixPath(name).suffix.lower()
            in {".png", ".jpg", ".jpeg", ".gif", ".webp"}
        ]
        assert images, "No zako typeA images in ZIP"
        for name in (*images, "image/zako/typeB/thumbnail.png"):
            assert archive.getinfo(name).file_size > 0, f"Empty zako image: {name}"
        for index in range(6):
            name = f"image/omikuji/om{index}.png"
            assert name in names, f"Missing ZIP entry: {name}"
            assert archive.getinfo(name).file_size > 0, f"Empty omikuji image: {name}"
        assert not any(name.startswith("discord_bot/") for name in names)
        assert "adapters/inbound/sqs/jobs.py" not in names
        assert "application/usecases/command_intake_usecase.py" not in names
        assert "application/usecases/command_worker_usecase.py" not in names
        assert "application/usecases/handle_command_usecase.py" not in names
        assert "application/support/diagnostics.py" not in names
        native = []
        versions = {}
        for name in names:
            parts = PurePosixPath(name).parts
            assert (
                not name.startswith("/") and ".." not in parts and "\\" not in name
            ), name
            assert not name.endswith((".pyd", ".dll", ".pyc")), name
            if name.endswith(".so"):
                header = archive.read(name)[:20]
                assert header[:5] == b"\x7fELF\x02" and header[5] == 1, name
                assert struct.unpack_from("<H", header, 18)[0] == 183, (
                    f"not aarch64: {name}"
                )
                native.append(name)
            elif name.endswith(".py"):
                ast.parse(archive.read(name), filename=name)
            elif name.endswith(".dist-info/METADATA"):
                metadata = BytesParser().parsebytes(archive.read(name))
                versions[metadata["Name"].lower()] = metadata["Version"]
        assert native, "No native libraries found"
        assert versions == {
            "cryptography": "50.0.2",
            "cffi": "2.1.1",
            "pycparser": "3.12",
            "boto3": "1.44.12",
            "botocore": "1.44.12",
            "jmespath": "1.1.0",
            "s3transfer": "0.19.3",
            "python-dateutil": "2.9.0.post0",
            "six": "1.17.0",
            "urllib3": "2.8.0",
        }, versions
        print(
            f"Verified {len(names)} ZIP entries, {len(native)} Linux aarch64 libraries, pinned dependencies"
        )


if __name__ == "__main__":
    check(sys.argv[1])
