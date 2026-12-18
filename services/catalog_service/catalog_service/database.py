from sqlalchemy import create_engine, text
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from catalog_service.config import settings


class Base(DeclarativeBase):
    pass


def make_sessions(database_url: str | None = None):
    engine = create_engine(
        database_url or settings.catalog_database_url,
        pool_pre_ping=True,
        connect_args={"connect_timeout": 5} if (database_url or settings.catalog_database_url).startswith("postgresql") else {},
    )
    return sessionmaker(engine, expire_on_commit=False), engine


def create_schema(engine):
    with engine.begin() as connection:
        if connection.dialect.name == "postgresql":
            connection.execute(text("SELECT pg_advisory_xact_lock(hashtext('catalog-schema'))"))
        Base.metadata.create_all(connection)
        if connection.dialect.name == "postgresql":
            connection.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
            connection.execute(text(
                "CREATE INDEX IF NOT EXISTS ix_products_name_trgm "
                "ON products USING gin (name gin_trgm_ops)"
            ))
