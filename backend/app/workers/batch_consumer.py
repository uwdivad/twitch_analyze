"""Shared Kafka -> ClickHouse batch consumer loop.

Subclasses name the topic/group and say how to parse a record and insert a batch.
The loop batches records, inserts them, and commits offsets only after a successful
insert; while an insert is failing it stops fetching so the in-memory batch stays
bounded, and retries the same batch.

All three consumers (chat, transcripts, OCR readings) run this loop.
"""

import asyncio
import logging
import signal
from collections.abc import Callable
from contextlib import suppress
from typing import Any, Generic, TypeVar

from aiokafka import AIOKafkaConsumer

from app.core.config import Settings, get_settings
from app.core.metrics import WORKER_BATCHES_INSERTED, WORKER_KAFKA_CONNECTED
from app.storage.clickhouse import ClickHouseRepository

logger = logging.getLogger(__name__)

T = TypeVar("T")


def record_location(record: Any) -> str:
    return (
        f"{getattr(record, 'topic', '<unknown>')}:"
        f"{getattr(record, 'partition', '<unknown>')}:"
        f"{getattr(record, 'offset', '<unknown>')}"
    )


def install_stop_signals(loop: asyncio.AbstractEventLoop, stop: Callable[[], None]) -> None:
    """Stop the worker on SIGINT/SIGTERM where the loop supports signal handlers."""
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop)
        except NotImplementedError:
            # Windows event loops have no signal handlers; Ctrl+C still ends the
            # process through KeyboardInterrupt.
            return


class BatchConsumerWorker(Generic[T]):
    # Human name used in log lines ("transcript", "OCR reading").
    label = "record"
    # What one inserted batch holds, for the "Inserted N ..." line; "<label> rows" when None.
    rows_label: str | None = None

    def __init__(self, batch_size: int = 100, flush_interval_seconds: float = 1.0) -> None:
        settings = get_settings()
        self._settings = settings
        self._batch_size = batch_size
        self._flush_interval_seconds = flush_interval_seconds
        self._stop = asyncio.Event()
        self._consumer = AIOKafkaConsumer(
            self.topic(settings),
            bootstrap_servers=settings.kafka_bootstrap_servers,
            group_id=self.group_id(settings),
            enable_auto_commit=False,
            auto_offset_reset="earliest",
        )
        self._repo: ClickHouseRepository | None = None

    # -- subclass hooks -------------------------------------------------------

    def topic(self, settings: Settings) -> str:
        raise NotImplementedError

    def group_id(self, settings: Settings) -> str:
        raise NotImplementedError

    def parse(self, record: Any) -> T | None:
        """Return the parsed item, or None to skip (and commit past) a bad record."""
        raise NotImplementedError

    async def ensure_schema(self, repo: Any) -> None:
        raise NotImplementedError

    async def insert(self, repo: Any, batch: list[T]) -> None:
        raise NotImplementedError

    async def before_insert_retry(self, repo: Any) -> None:
        """Called before re-inserting a batch whose previous insert failed."""

    async def connect_repo(self) -> Any:
        settings = self._settings
        return await ClickHouseRepository.connect(
            host=settings.clickhouse_host,
            port=settings.clickhouse_port,
            username=settings.clickhouse_username,
            password=settings.clickhouse_password,
            database=settings.clickhouse_database,
        )

    # -- loop -----------------------------------------------------------------

    async def run(self) -> None:
        self._repo = await self.connect_repo()
        await self.ensure_schema(self._repo)
        await self._start_consumer_with_retry()
        WORKER_KAFKA_CONNECTED.set(1)
        logger.info("%s consumer started", self.label[:1].upper() + self.label[1:])
        batch: list[T] = []
        retry_pending = False
        last_flush = asyncio.get_running_loop().time()

        try:
            while not self._stop.is_set():
                consumed_records = False
                if retry_pending:
                    # A batch is awaiting an insert retry: do not fetch more records so
                    # the in-memory batch stays bounded while ClickHouse is unavailable.
                    await asyncio.sleep(self._flush_interval_seconds)
                else:
                    records = await self._consumer.getmany(timeout_ms=500, max_records=self._batch_size)
                    for partition_records in records.values():
                        for record in partition_records:
                            consumed_records = True
                            item = self.parse(record)
                            if item is not None:
                                batch.append(item)

                now = asyncio.get_running_loop().time()
                should_flush = batch and (
                    retry_pending
                    or len(batch) >= self._batch_size
                    or now - last_flush >= self._flush_interval_seconds
                )
                if should_flush:
                    if retry_pending:
                        await self.before_insert_retry(self._repo)
                    try:
                        await self.insert(self._repo, batch)
                    except Exception:
                        retry_pending = True
                        logger.exception(
                            "Failed to insert %s batch; will retry without committing offsets", self.label
                        )
                    else:
                        retry_pending = False
                        WORKER_BATCHES_INSERTED.inc()
                        await self._commit_offsets()
                        logger.info(
                            "Inserted %s %s into ClickHouse", len(batch), self.rows_label or f"{self.label} rows"
                        )
                        batch.clear()
                        last_flush = now
                elif consumed_records and not batch:
                    await self._commit_offsets()
        finally:
            try:
                if batch:
                    try:
                        await self.insert(self._repo, batch)
                    except Exception:
                        logger.exception(
                            "Failed to insert final %s batch; leaving offsets uncommitted", self.label
                        )
                    else:
                        WORKER_BATCHES_INSERTED.inc()
                        await self._commit_offsets()
            finally:
                try:
                    await self._consumer.stop()
                finally:
                    WORKER_KAFKA_CONNECTED.set(0)

    async def _commit_offsets(self) -> None:
        # Commit failures (e.g. CommitFailedError during a rebalance) must not crash the
        # worker: the uncommitted records are simply replayed, and replay is safe because
        # the target table is a ReplacingMergeTree keyed for dedup.
        try:
            await self._consumer.commit()
        except Exception:
            logger.exception("Kafka offset commit failed; continuing (replay is deduplicated by ClickHouse)")

    def stop(self) -> None:
        self._stop.set()

    async def _start_consumer_with_retry(self, attempts: int = 30, delay_seconds: float = 2.0) -> None:
        for attempt in range(1, attempts + 1):
            try:
                await self._consumer.start()
                return
            except Exception:
                with suppress(Exception):
                    await self._consumer.stop()
                if attempt == attempts:
                    raise
                logger.warning(
                    "Kafka is not ready yet; retrying %s consumer start (%s/%s)", self.label, attempt, attempts
                )
                await asyncio.sleep(delay_seconds)
