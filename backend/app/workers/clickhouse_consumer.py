"""Kafka -> ClickHouse writer for chat messages (live chat and VOD replays)."""

import asyncio
import logging
from typing import Any

from prometheus_client import start_http_server

from app.core.config import Settings, get_settings
from app.core.json import loads
from app.core.logging_setup import configure_logging
from app.models.chat import ChatMessage
from app.storage.clickhouse import ClickHouseRepository  # noqa: F401 - patched by tests
from app.workers.batch_consumer import BatchConsumerWorker, install_stop_signals, record_location

logger = logging.getLogger(__name__)


def chat_message_from_record(record: Any) -> ChatMessage | None:
    try:
        return ChatMessage.model_validate(loads(record.value))
    except Exception:
        logger.exception("Skipping invalid Kafka chat message at %s", record_location(record))
        return None


class ClickHouseConsumerWorker(BatchConsumerWorker[ChatMessage]):
    label = "ClickHouse"
    rows_label = "chat messages"

    def __init__(self, batch_size: int = 1000, flush_interval_seconds: float = 1.0) -> None:
        super().__init__(batch_size=batch_size, flush_interval_seconds=flush_interval_seconds)

    def topic(self, settings: Settings) -> str:
        return settings.kafka_chat_topic

    def group_id(self, settings: Settings) -> str:
        return settings.kafka_consumer_group

    def parse(self, record: Any) -> ChatMessage | None:
        return chat_message_from_record(record)

    async def ensure_schema(self, repo: Any) -> None:
        # The init SQL never re-runs on existing volumes, and this worker inserts the
        # `source` column, so every insert fails until the migration succeeds. Retry
        # with backoff and exit (container restarts us) if it never succeeds.
        await self._ensure_schema_with_retry()

    async def insert(self, repo: Any, batch: list[ChatMessage]) -> None:
        await repo.insert_messages(batch)

    async def before_insert_retry(self, repo: Any) -> None:
        # The previous insert failed; the schema may have been missing
        # (e.g. ClickHouse volume replaced), so re-apply it best effort.
        await self._ensure_schema_best_effort()

    async def _ensure_schema_with_retry(self, attempts: int = 30, delay_seconds: float = 2.0) -> None:
        if self._repo is None:
            raise RuntimeError("ClickHouse repository is not connected")
        for attempt in range(1, attempts + 1):
            try:
                await self._repo.ensure_vod_schema()
                return
            except Exception:
                if attempt == attempts:
                    raise
                logger.warning(
                    "Failed to ensure VOD ClickHouse schema; retrying (%s/%s)",
                    attempt,
                    attempts,
                    exc_info=True,
                )
                await asyncio.sleep(delay_seconds)

    async def _ensure_schema_best_effort(self) -> None:
        if self._repo is None:
            return
        try:
            await self._repo.ensure_vod_schema()
        except Exception:
            logger.exception("Failed to re-apply VOD ClickHouse schema before insert retry")


async def main() -> None:
    configure_logging(get_settings(), "clickhouse-consumer")
    start_http_server(9101)
    worker = ClickHouseConsumerWorker()
    install_stop_signals(asyncio.get_running_loop(), worker.stop)
    await worker.run()


if __name__ == "__main__":
    asyncio.run(main())
