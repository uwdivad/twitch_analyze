"""Kafka -> ClickHouse writer for stream OCR readings.

Each reading is published twice with the same ``reading_id`` (pending, then with the
agent outcome); both rows are inserted and ``ReplacingMergeTree(updated_at)`` keeps
the newer one.
"""

import asyncio
import logging
from typing import Any

from prometheus_client import start_http_server

from app.core.config import Settings, get_settings
from app.core.json import loads
from app.core.logging_setup import configure_logging
from app.models.ocr import OcrReading
from app.storage.clickhouse import ClickHouseRepository  # noqa: F401 - patched by tests
from app.workers.batch_consumer import BatchConsumerWorker, install_stop_signals, record_location

logger = logging.getLogger(__name__)


def ocr_reading_from_record(record: Any) -> OcrReading | None:
    try:
        return OcrReading.model_validate(loads(record.value))
    except Exception:
        logger.exception("Skipping invalid Kafka OCR reading at %s", record_location(record))
        return None


class OcrConsumerWorker(BatchConsumerWorker[OcrReading]):
    label = "OCR reading"

    def topic(self, settings: Settings) -> str:
        return settings.kafka_ocr_topic

    def group_id(self, settings: Settings) -> str:
        return settings.kafka_ocr_consumer_group

    def parse(self, record: Any) -> OcrReading | None:
        return ocr_reading_from_record(record)

    async def ensure_schema(self, repo: Any) -> None:
        await repo.ensure_ocr_schema()

    async def insert(self, repo: Any, batch: list[OcrReading]) -> None:
        await repo.insert_ocr_readings(batch)


async def main() -> None:
    configure_logging(get_settings(), "ocr-consumer")
    start_http_server(9103)
    worker = OcrConsumerWorker()
    install_stop_signals(asyncio.get_running_loop(), worker.stop)
    await worker.run()


if __name__ == "__main__":
    asyncio.run(main())
