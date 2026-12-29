"""One synchronous consumer per transport. Acknowledge only after processing."""
from collections import deque
from typing import Protocol

from .events import Event
from .validators import Evidence


class EventSink(Protocol):
    def accept(self, raw: bytes) -> str: ...


class Transport(Protocol):
    def publish(self, event: Event | Evidence) -> None: ...
    def consume_one(self, processor: EventSink, timeout_ms: int = 1000) -> str | None: ...


class MemoryTransport:
    def __init__(self):
        self.queue = deque()

    def publish(self, event):
        self.queue.append(event.encode())

    def consume_one(self, processor, timeout_ms=1000):
        if not self.queue:
            return None
        status = processor.accept(self.queue[0])
        self.queue.popleft()
        return status


class KafkaTransport:
    def __init__(self, topic, group, servers="localhost:9092"):
        from kafka import KafkaConsumer, KafkaProducer

        self.topic = topic
        self.producer = KafkaProducer(bootstrap_servers=servers, acks="all")
        self.consumer = KafkaConsumer(topic, bootstrap_servers=servers, group_id=group,
                                      auto_offset_reset="earliest", enable_auto_commit=False)

    def publish(self, event):
        self.producer.send(self.topic, key=(event.transaction_id if isinstance(event, Evidence) else event.payment.transaction_id).encode(),
                           value=event.encode()).get(timeout=15)

    def consume_one(self, processor, timeout_ms=1000):
        try:
            batch = self.consumer.poll(timeout_ms=timeout_ms, max_records=1)
            for records in batch.values():
                for record in records:
                    status = processor.accept(record.value)
                    self.consumer.commit()
                    return status
        except Exception:
            # Never advance past a failed record on the next poll.
            self.consumer.close(autocommit=False)
            raise

    def close(self):
        self.consumer.close(autocommit=False)
        self.producer.close()
