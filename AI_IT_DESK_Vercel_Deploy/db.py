import logging
import os

import psycopg
from fastapi import HTTPException
from psycopg.rows import dict_row


logger = logging.getLogger(__name__)


def get_connection() -> psycopg.Connection:
    database_url = os.getenv("SUPABASE_DB_URL", "").strip()
    if not database_url:
        raise HTTPException(
            status_code=503,
            detail="Supabase is not configured. Set SUPABASE_DB_URL in the deployment environment.",
        )

    try:
        return psycopg.connect(
            database_url,
            connect_timeout=8,
            prepare_threshold=None,
            sslmode="require",
            row_factory=dict_row,
        )
    except psycopg.Error as exc:
        logger.exception("Could not connect to the configured Supabase database.")
        raise HTTPException(
            status_code=503,
            detail="The Supabase database is unavailable. Check SUPABASE_DB_URL and try again.",
        ) from exc
