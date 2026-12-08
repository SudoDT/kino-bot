Initial schema created by `python -m app.seed` (Base.metadata.create_all).

For fresh PostgreSQL deployments you can either:
  * run `python -m app.seed` (creates all tables, seeds plans/genres/settings), or
  * run `alembic revision --autogenerate -m "init"` then `alembic upgrade head`.

The seed path is recommended for the first install because it also inserts the
required plan, genre, settings and payment-provider rows.
