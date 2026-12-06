"""One-shot feed curation + ingestion runner for manual or scheduled execution."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import select  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.database import session_scope  # noqa: E402
from app.models import Source  # noqa: E402
from app.services.ingestion import ingest_source  # noqa: E402
from app.services.source_curation import curate_sources  # noqa: E402


def main() -> int:
    settings = get_settings()
    with session_scope() as db:
        curated = curate_sources(db)
        db.commit()
        print(f"Curated sources: aihot_created={curated['aihot_created']}, disabled={curated['disabled']}")

        sources = list(
            db.scalars(
                select(Source)
                .where(
                    Source.enabled.is_(True),
                    Source.adapter_type.notin_(("demo", "release_archive", "curated_official", "editorial_reference")),
                )
                .order_by(Source.adapter_type != "aihot", Source.name)
            )
        )
        total_inserted = 0
        failed = 0
        for src in sources:
            res = ingest_source(db, src, settings)
            total_inserted += res.inserted
            if res.status == "error":
                failed += 1
            print(f"  [{res.status}] {src.name}: +{res.inserted} inserted, {res.skipped} skipped" + (f" ({res.error})" if res.error else ""))
        print(f"Done: {len(sources)} sources synced, +{total_inserted} new items, {failed} errors.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
