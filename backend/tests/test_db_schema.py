from app.core.database import build_engine_kwargs


def test_sqlite_engine_kwargs_sets_check_same_thread():
    kwargs = build_engine_kwargs("sqlite:///./test.db")
    assert kwargs["connect_args"] == {"check_same_thread": False}
    assert "pool_size" not in kwargs


def test_postgres_engine_kwargs_sets_bounded_pool():
    kwargs = build_engine_kwargs("postgresql+psycopg://soil:pass@localhost:5432/smart_soil")
    assert kwargs["pool_pre_ping"] is True
    assert kwargs["pool_size"] == 5
    assert kwargs["max_overflow"] == 5
    assert kwargs["pool_recycle"] == 1800
