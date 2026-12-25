import asyncio
import logging
from typing import Any

from prometheus_client import start_http_server

from app.core.config import Settings, get_settings
from app.core.json import loads
from app.core.logging_setup import configure_logging
from app.models.chat import TranscriptSegment
from app.storage.clickhouse import ClickHouseRepository  # noqa: F401 - patched by tests
from app.workers.batch_consumer import BatchConsumerWorker, install_stop_signals, record_location

logger = logging.getLogger(__name__)


def transcript_segment_from_record(record: Any) -> TranscriptSegment | None:
    try:
        return TranscriptSegment.model_validate(loads(record.value))
    except Exception:
        logger.exception("Skipping invalid Kafka transcript segment at %s", record_location(record))
        return None


class TranscriptConsumerWorker(BatchConsumerWorker[TranscriptSegment]):
    label = "transcript"

    def topic(self, settings: Settings) -> str:
        return settings.kafka_transcript_topic

    def group_id(self, settings: Settings) -> str:
        return settings.kafka_transcript_consumer_group

    def parse(self, record: Any) -> TranscriptSegment | None:
        return transcript_segment_from_record(record)

    async def ensure_schema(self, repo: Any) -> None:
        await repo.ensure_transcript_segments_table()

    async def insert(self, repo: Any, batch: list[TranscriptSegment]) -> None:
        await repo.insert_transcript_segments(batch)


async def main() -> None:
    configure_logging(get_settings(), "transcript-consumer")
    start_http_server(9102)
    worker = TranscriptConsumerWorker()
    install_stop_signals(asyncio.get_running_loop(), worker.stop)
    await worker.run()


if __name__ == "__main__":
    asyncio.run(main())
