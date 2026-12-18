from alembic import context
from sqlalchemy import engine_from_config, pool

from app.config import get_settings

config = context.config
config.set_main_option("sqlalchemy.url", get_settings().database_url)


def run_migrations_offline() -> None:
    context.configure(url=config.get_main_option("sqlalchemy.url"), literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(config.get_section(config.config_ini_section), prefix="sqlalchemy.", poolclass=pool.NullPool)
    with connectable.connect() as connection:
        # A table lock that isn't free within 10 s fails the migration (and so this deploy; the running version
        # keeps serving) instead of every page queueing behind it while a long transaction finishes.
        connection.exec_driver_sql("SET lock_timeout = '10s'")
        connection.commit()  # else Alembic sees this transaction as the caller's and never commits the migrations
        context.configure(connection=connection)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
