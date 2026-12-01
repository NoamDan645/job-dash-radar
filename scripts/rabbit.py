import os

import pika
from dotenv import load_dotenv

load_dotenv()

# "linkcheck" is not a source: it opens the links of feed jobs to see if they closed
ATS_TYPES = ["comeet", "greenhouse", "techmap", "sheet", "excel", "telegram", "eyeing", "linkcheck"]
RETRY_DELAY_MS = 60_000


def connect():
    credentials = pika.PlainCredentials("noam", os.environ["RABBITMQ_PASSWORD"])
    parameters = pika.ConnectionParameters(
        host=os.environ.get("RABBITMQ_HOST", "localhost"),
        credentials=credentials,
        # A worker answers heartbeats only between messages, and one Eyeing scan can take
        # several minutes. With the default 60 seconds RabbitMQ would drop the connection
        # mid-scan and hand the note out again, over and over.
        heartbeat=1800,
    )
    return pika.BlockingConnection(parameters)


def setup(channel):
    channel.exchange_declare(exchange="scrape", exchange_type="direct", durable=True)

    for ats in ATS_TYPES:
        channel.queue_declare(queue=f"scrape.{ats}", durable=True)
        channel.queue_bind(queue=f"scrape.{ats}", exchange="scrape", routing_key=ats)

        channel.queue_declare(
            queue=f"scrape.{ats}.wait",
            durable=True,
            arguments={
                "x-message-ttl": RETRY_DELAY_MS,
                "x-dead-letter-exchange": "scrape",
                "x-dead-letter-routing-key": ats,
            },
        )

    channel.queue_declare(queue="scrape.dlq", durable=True)


if __name__ == "__main__":
    connection = connect()
    setup(connection.channel())
    print("RabbitMQ is ready")
    connection.close()
