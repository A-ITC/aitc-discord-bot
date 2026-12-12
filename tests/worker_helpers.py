"""Exercise the same inbound conversion and use case as the SQS handler."""
from adapters.inbound.sqs.worker_input import worker_input


def process(service, value):
    return service.execute(worker_input(value))
