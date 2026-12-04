import logging
import threading
import time
from datetime import datetime, timedelta, timezone

from memory_service.core.time import utcnow_iso
from memory_service.storage import checkpoint_repo, event_repo, fts

logger = logging.getLogger(__name__)


class Worker(threading.Thread):
    def __init__(self, service, settings):
        super().__init__(daemon=True)
        self.service = service
        self.settings = settings
        self._stop_event = threading.Event()
        self._last_cleanup = 0.0

    def run(self) -> None:
        while not self._stop_event.is_set():
            try:
                self.process_once()
                if time.time() - self._last_cleanup >= self.settings.cleanup_interval_seconds:
                    self.cleanup()
                    self._last_cleanup = time.time()
            except Exception:
                logger.exception("worker iteration failed")
            self._stop_event.wait(self.settings.worker_poll_seconds)

    def process_once(self) -> bool:
        now = utcnow_iso()
        cutoff = (
            datetime.now(timezone.utc)
            - timedelta(seconds=self.settings.worker_lease_seconds)
        ).isoformat()
        with self.service.db.write() as conn:
            event = event_repo.claim_next(conn, now, cutoff)
        if event is None:
            return False
        self.service.process_event(event["event_id"])
        return True

    def cleanup(self) -> None:
        now = utcnow_iso()
        with self.service.db.write() as conn:
            expired = conn.execute(
                "SELECT mi.memory_id FROM memory_item mi "
                "JOIN memory_version mv ON mi.memory_id = mv.memory_id AND mi.current_version = mv.version "
                "WHERE mi.status='active' AND mv.expire_at IS NOT NULL AND mv.expire_at < ?",
                (now,),
            ).fetchall()
            for row in expired:
                fts.remove_memory(conn, row["memory_id"])
            conn.execute(
                "UPDATE memory_item SET status='expired', updated_at=? "
                "WHERE memory_id IN ("
                "  SELECT mi.memory_id FROM memory_item mi "
                "  JOIN memory_version mv ON mi.memory_id = mv.memory_id AND mi.current_version = mv.version "
                "  WHERE mi.status='active' AND mv.expire_at IS NOT NULL AND mv.expire_at < ?"
                ")",
                (now, now),
            )
            event_repo.purge_expired_payloads(conn, now)
            checkpoint_repo.delete_expired(conn, now)

    def stop(self) -> None:
        self._stop_event.set()
