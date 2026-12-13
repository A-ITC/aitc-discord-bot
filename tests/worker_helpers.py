"""Current wire inputs and explicit internal execution fixtures for use-case tests."""
from application.dto.command_worker_dto import CommandWorkerInput
from adapters.inbound.discord.command_mapper import map_command
from adapters.inbound.sqs.worker_input import worker_input
from domain.services.gatcha_rules import ADMIN_ROLE_ID


class ExecutionFixture(dict):
    """Internal business-state fixture; not a supported SQS message."""

    def request(self):
        operation = self['action']['sub_command']
        arguments = dict(self.get('args', {}))
        menu = operation in ('register', 'remove')
        if menu:
            data = {'type': 3, 'name': 'gatcha ' + operation, 'target_id': arguments['message_id']}
        else:
            if 'slots' in arguments:
                slot = arguments.pop('slots')[0]
                arguments.update(day=('MON', 'TUE', 'WED', 'THU', 'FRI', 'SAT', 'SUN')[slot['day']], hour=slot['hour'])
            options = [{'name': name, 'type': 4 if name == 'hour' else 3, 'value': value}
                       for name, value in arguments.items()]
            path = operation.split()
            node = {'name': path[-1], 'type': 1, 'options': options}
            if len(path) == 2:
                node = {'name': path[0], 'type': 2, 'options': [node]}
            data = {'name': 'gatcha', 'type': 1, 'options': [node]}
        message = {name: self[name] for name in ('id', 'timestamp', 'guild_id', 'channel_id',
                                                'application_id', 'token', 'created_at', 'deadline')}
        message.update(version=1, kind='command', roles=[ADMIN_ROLE_ID], data=data)
        mapped = map_command(data)
        return CommandWorkerInput(message, mapped.command, failure=mapped.failure,
                                  message_menu=mapped.message_menu, action=mapped.action)


def process(service, value):
    request = value.request() if isinstance(value, ExecutionFixture) else worker_input(value)
    return service.execute(request)
