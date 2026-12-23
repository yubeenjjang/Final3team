"""W69 TC-04: 재수집(같은 값·바뀐 값) 뒤에도 관심·후기가 같은 축제를 가리키는지."""
import os
from dataclasses import replace

import pytest
from sqlalchemy import text

from api.ingestion.db import create_ingestion_engine
from api.ingestion.festivals.store import FestivalStore

from .test_i10_store import NOW, record  # noqa: F401


@pytest.mark.db
def test_w69_tc04_favorite_and_review_survive_recollection(db_engine, record):  # noqa: F811
    store = FestivalStore(db_engine)
    assert store.finish_job(store.start_job(NOW), [record], []).inserted == 1
    owner = create_ingestion_engine(os.environ["TEST_DB_MIGRATION_URL"])
    uid = "00000000-0000-4000-8000-0000000069a4"
    refs = text("""SELECT f.festival_id, (SELECT count(*) FROM favorites v WHERE v.festival_id=f.festival_id),
        (SELECT string_agg(review_id||body||rating, ',') FROM festival_reviews r WHERE r.festival_id=f.festival_id) FROM festivals f""")
    try:
        with owner.begin() as c:
            fid = c.execute(text("SELECT festival_id FROM festivals")).scalar_one()
            c.execute(text("INSERT INTO users(user_id,email,password_hash) VALUES (:u,'w69-tc04@example.test','x') ON CONFLICT DO NOTHING"), {"u": uid})
            c.execute(text("INSERT INTO profiles(user_id) VALUES (:u) ON CONFLICT DO NOTHING"), {"u": uid})
            c.execute(text("INSERT INTO favorites(user_id,festival_id) VALUES (:u,:f)"), {"u": uid, "f": fid})
            c.execute(text("INSERT INTO festival_reviews(review_id,user_id,festival_id,body,rating) VALUES ('rv_W69TC04',:u,:f,'좋아요',5)"), {"u": uid, "f": fid})
            before = c.execute(refs).all()
        same = store.finish_job(store.start_job(NOW), [record], [])
        changed = store.finish_job(store.start_job(NOW), [replace(record, title="바뀐 이름", raw_checksum="changed")], [])
        assert (same.inserted, same.updated, changed.inserted, changed.updated) == (0, 0, 0, 1)
        with owner.connect() as c:
            assert c.execute(refs).all() == before == [(fid, 1, "rv_W69TC04좋아요5")]
            assert c.execute(text("SELECT title FROM festivals")).scalar_one() == "바뀐 이름"
    finally:
        with owner.begin() as c:
            c.execute(text("DELETE FROM festival_reviews WHERE user_id=:u"), {"u": uid})
            c.execute(text("DELETE FROM favorites WHERE user_id=:u"), {"u": uid})
            c.execute(text("DELETE FROM profiles WHERE user_id=:u"), {"u": uid})
            c.execute(text("DELETE FROM users WHERE user_id=:u"), {"u": uid})
        owner.dispose()
