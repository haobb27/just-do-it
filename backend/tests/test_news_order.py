from datetime import datetime, timedelta, timezone
from uuid import uuid4

from app.models import NewsItem


def test_news_orders_by_publication_not_reverse_import_order(client, db_session, source):
    now = datetime(2026, 11, 20, tzinfo=timezone.utc)
    rows = []
    for name, published, fetched in [
        ("TEST_ONLY latest", now, now),
        ("TEST_ONLY older imported later", now - timedelta(days=2), now + timedelta(seconds=1)),
    ]:
        row = NewsItem(
            source=source,
            external_id=uuid4().hex,
            title=name,
            summary="Hand-authored test fixture",
            url="https://openai.com/test-only/order",
            published_at=published,
            fetched_at=fetched,
            domain="ai",
            is_demo=False,
        )
        db_session.add(row)
        rows.append(row)
    db_session.flush()
    response = client.get("/api/v1/news", params={"source_id": str(source.id)})
    assert response.status_code == 200
    assert [item["id"] for item in response.json()["items"]] == [str(row.id) for row in rows]
