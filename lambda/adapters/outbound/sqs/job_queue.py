"""Serialize jobs and apply the command queue's existing delivery delay."""
import json
import os


class SqsJobQueue:
    def __init__(self, client, *, delay=3):
        self.client, self.delay = client, delay

    def enqueue(self, job):
        options = {} if self.delay is None else {"DelaySeconds": self.delay}
        self.client().send_message(QueueUrl=os.environ["GATCHA_QUEUE_URL"],
                                   MessageBody=json.dumps(job), **options)
