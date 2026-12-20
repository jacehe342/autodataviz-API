# history/db.py
"""
MySQL connection helpers and schema definitions for the history package.

Connection settings are read from environment variables. A '.env' file in
the project root is loaded automatically, so local development needs no
extra configuration beyond that file:

    MYSQL_HOST      MySQL server host     (default: 127.0.0.1)
    MYSQL_PORT      MySQL server port     (default: 3306)
    MYSQL_USER      MySQL user name       (default: root)
    MYSQL_PASSWORD  MySQL user password   (default: empty)
    MYSQL_DATABASE  Database name to use  (default: autodataviz)

Typical usage:
    from history.db import init_database
    init_database()      # creates the database and table when missing

    from history.db import connect
    conn = connect()     # connection to the configured database

The database and tables can be created automatically by running:
    python history/init_db.py

All comments and messages are in English.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import pymysql
from dotenv import load_dotenv

# Project root directory (the folder that contains 'history', 'web', ...)
PROJECT_ROOT = Path(__file__).resolve().parent.parent

# Path of the '.env' file that stores the local connection settings
ENV_FILE = PROJECT_ROOT / ".env"

# Load the '.env' file once at import time. Existing environment variables
# are never overridden by load_dotenv, so shell-provided values still win.
load_dotenv(ENV_FILE)

# Default values used when an environment variable is not set
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 3306
DEFAULT_USER = "root"
DEFAULT_PASSWORD = ""
DEFAULT_DATABASE = "autodataviz"

# Name of the table that stores every analysis history record
HISTORY_TABLE = "history_records"

# Additional tables created alongside the history table
DATASETS_TABLE = "datasets"
CHART_HISTORY_TABLE = "chart_history"
EXPORT_HISTORY_TABLE = "export_history"

# Only letters, digits, underscores and dollar signs are accepted in the
# database name, because identifiers cannot be passed as SQL parameters.
_VALID_IDENTIFIER = re.compile(r"^[A-Za-z0-9_$]+$")

# SQL statement that creates the history table when it does not exist yet.
# JSON columns hold the list-style fields of a HistoryRecord and DATETIME
# stores the creation time so records can be sorted chronologically.
CREATE_HISTORY_TABLE_SQL = f"""
CREATE TABLE IF NOT EXISTS `{HISTORY_TABLE}` (
    `id`              VARCHAR(64)  NOT NULL,
    `created_at`      DATETIME     NOT NULL,
    `entry_type`      VARCHAR(32)  NOT NULL DEFAULT 'quick_analysis',
    `title`           VARCHAR(255) NOT NULL DEFAULT 'Untitled Analysis',
    `prompt`          MEDIUMTEXT   NULL,
    `dataset_name`    VARCHAR(255) NOT NULL DEFAULT 'active_dataset.xlsx',
    `report_type`     VARCHAR(64)  NOT NULL DEFAULT '',
    `raw_text`        MEDIUMTEXT   NULL,
    `summary`         TEXT         NULL,
    `key_insights`    JSON         NULL,
    `recommendations` JSON         NULL,
    `sections`        JSON         NULL,
    `chart_path`      VARCHAR(512) NULL,
    PRIMARY KEY (`id`),
    KEY `idx_history_created_at` (`created_at`),
    KEY `idx_history_entry_type` (`entry_type`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
"""

# SQL statement that creates the datasets table when it does not exist yet.
# One row per dataset uploaded through the dashboard.
CREATE_DATASETS_TABLE_SQL = f"""
CREATE TABLE IF NOT EXISTS `{DATASETS_TABLE}` (
    `id`           INT UNSIGNED NOT NULL AUTO_INCREMENT,
    `name`         VARCHAR(255) NOT NULL,
    `stored_path`  VARCHAR(512) NOT NULL,
    `file_size`    BIGINT UNSIGNED NULL,
    `row_count`    INT UNSIGNED NULL,
    `column_count` INT UNSIGNED NULL,
    `column_names` JSON NULL,
    `uploaded_at`  DATETIME NOT NULL,
    PRIMARY KEY (`id`),
    KEY `idx_datasets_uploaded_at` (`uploaded_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
"""

# SQL statement that creates the chart history table when it does not exist yet.
# One row per generated chart; record_id links back to history_records.
CREATE_CHART_HISTORY_TABLE_SQL = f"""
CREATE TABLE IF NOT EXISTS `{CHART_HISTORY_TABLE}` (
    `id`           INT UNSIGNED NOT NULL AUTO_INCREMENT,
    `record_id`    VARCHAR(64) NULL,
    `chart_path`   VARCHAR(512) NOT NULL,
    `chart_type`   VARCHAR(64) NOT NULL DEFAULT 'matplotlib',
    `generated_at` DATETIME NOT NULL,
    PRIMARY KEY (`id`),
    KEY `idx_chart_history_record_id` (`record_id`),
    KEY `idx_chart_history_generated_at` (`generated_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
"""

# SQL statement that creates the export history table when it does not exist yet.
# One row per report exported through the dashboard.
CREATE_EXPORT_HISTORY_TABLE_SQL = f"""
CREATE TABLE IF NOT EXISTS `{EXPORT_HISTORY_TABLE}` (
    `id`           INT UNSIGNED NOT NULL AUTO_INCREMENT,
    `file_name`    VARCHAR(255) NOT NULL,
    `format`       VARCHAR(16) NOT NULL DEFAULT 'md',
    `content_size` BIGINT UNSIGNED NULL,
    `exported_at`  DATETIME NOT NULL,
    PRIMARY KEY (`id`),
    KEY `idx_export_history_exported_at` (`exported_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
"""

# Every table created by init_database(), safe to run repeatedly
ALL_TABLE_SQL = (
    CREATE_HISTORY_TABLE_SQL,
    CREATE_DATASETS_TABLE_SQL,
    CREATE_CHART_HISTORY_TABLE_SQL,
    CREATE_EXPORT_HISTORY_TABLE_SQL,
)


@dataclass(frozen=True)
class DatabaseConfig:
    """Resolved MySQL connection settings."""

    host: str = DEFAULT_HOST
    port: int = DEFAULT_PORT
    user: str = DEFAULT_USER
    password: str = DEFAULT_PASSWORD
    database: str = DEFAULT_DATABASE

    def validate(self) -> None:
        """Raise ValueError when the database name is not a safe identifier."""
        if not _VALID_IDENTIFIER.match(self.database):
            raise ValueError(
                "Invalid MySQL database name: only letters, digits, "
                "underscores and '$' are allowed."
            )


def load_db_config() -> DatabaseConfig:
    """Read the MySQL connection settings from the environment."""
    port_text = os.getenv("MYSQL_PORT", str(DEFAULT_PORT)).strip()
    try:
        port = int(port_text)
    except ValueError as exc:
        raise ValueError(f"Invalid MYSQL_PORT value: {port_text!r}") from exc

    database = os.getenv("MYSQL_DATABASE", DEFAULT_DATABASE).strip()
    return DatabaseConfig(
        host=os.getenv("MYSQL_HOST", DEFAULT_HOST).strip() or DEFAULT_HOST,
        port=port,
        user=os.getenv("MYSQL_USER", DEFAULT_USER).strip() or DEFAULT_USER,
        password=os.getenv("MYSQL_PASSWORD", DEFAULT_PASSWORD),
        database=database or DEFAULT_DATABASE,
    )


def connect(
    config: Optional[DatabaseConfig] = None,
    *,
    with_database: bool = True,
    autocommit: bool = False,
) -> pymysql.connections.Connection:
    """
    Open a new PyMySQL connection using the resolved settings.

    Args:
        config:        Settings to use (loaded from the environment if None).
        with_database: When False, connect to the server without selecting a
                       database (needed for CREATE DATABASE).
        autocommit:    Enable autocommit for this connection.
    """
    cfg = config or load_db_config()
    kwargs = {
        "host": cfg.host,
        "port": cfg.port,
        "user": cfg.user,
        "password": cfg.password,
        "charset": "utf8mb4",
        "autocommit": autocommit,
        "connect_timeout": 5,
    }
    if with_database:
        kwargs["database"] = cfg.database
    return pymysql.connect(**kwargs)


def create_database(config: Optional[DatabaseConfig] = None) -> DatabaseConfig:
    """Create the configured database when it does not exist yet."""
    cfg = config or load_db_config()
    cfg.validate()

    # Connect without selecting a database so CREATE DATABASE can run
    conn = connect(cfg, with_database=False, autocommit=True)
    try:
        with conn.cursor() as cursor:
            cursor.execute(
                f"CREATE DATABASE IF NOT EXISTS `{cfg.database}` "
                "CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
            )
    finally:
        conn.close()
    return cfg


def create_tables(config: Optional[DatabaseConfig] = None) -> DatabaseConfig:
    """Create all history tables inside the configured database if missing."""
    cfg = config or load_db_config()
    cfg.validate()

    conn = connect(cfg, autocommit=True)
    try:
        with conn.cursor() as cursor:
            for sql in ALL_TABLE_SQL:
                cursor.execute(sql)
    finally:
        conn.close()
    return cfg


def init_database(config: Optional[DatabaseConfig] = None) -> DatabaseConfig:
    """Create the database and its tables; safe to run repeatedly."""
    cfg = create_database(config)
    create_tables(cfg)
    return cfg


def describe_mysql_error(exc: BaseException, config: DatabaseConfig) -> str:
    """Translate a PyMySQL error into an actionable English message."""
    code = exc.args[0] if exc.args else None

    if code in (1049, 1146):
        return (
            "The MySQL history database is not initialized. Run "
            "'python history/init_db.py' in the project root to create the "
            "database and tables."
        )
    if code == 1045:
        return (
            f"MySQL access denied for user '{config.user}' at {config.host}. "
            "Check MYSQL_USER and MYSQL_PASSWORD in the project '.env' file."
        )
    if code == 2003:
        return (
            f"Cannot connect to MySQL at {config.host}:{config.port}. Make sure "
            "the MySQL server is running and MYSQL_HOST / MYSQL_PORT in the "
            "project '.env' file are correct."
        )
    return f"MySQL error: {exc}"
