# database/records.py
"""
Database helpers for dataset, chart, and export records.

This module provides independent insert functions for the three
additional database tables:

  - datasets       — uploaded dataset metadata.
  - chart_history  — generated chart information.
  - export_history — successfully exported report information.

All comments and messages are in English.
"""

import json
from datetime import datetime

from database.db import (
    connect,
    DATASETS_TABLE,
    CHART_HISTORY_TABLE,
    EXPORT_HISTORY_TABLE,
)


def insert_dataset_record(
    name: str,
    stored_path: str,
    file_size: int,
    row_count: int,
    column_count: int,
    column_names: list,
) -> None:
    """
    Insert uploaded dataset metadata into the datasets table.

    Args:
        name:         Original uploaded file name.
        stored_path:  Actual path where the dataset is stored.
        file_size:    Uploaded file size in bytes.
        row_count:    Number of data rows.
        column_count: Number of dataset columns.
        column_names: List of column names.
    """

    conn = connect()

    try:
        with conn.cursor() as cursor:
            cursor.execute(
                f"""
                INSERT INTO `{DATASETS_TABLE}` (
                    `name`,
                    `stored_path`,
                    `file_size`,
                    `row_count`,
                    `column_count`,
                    `column_names`,
                    `uploaded_at`
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    name,
                    stored_path,
                    file_size,
                    row_count,
                    column_count,
                    json.dumps(column_names, ensure_ascii=False),
                    datetime.now(),
                ),
            )

        # Commit the dataset metadata after a successful insert
        conn.commit()

    except Exception:
        conn.rollback()
        raise

    finally:
        conn.close()


def insert_chart_record(
    record_id: str,
    chart_path: str,
    chart_type: str = "matplotlib",
) -> None:
    """
    Insert generated chart metadata into the chart_history table.

    Args:
        record_id:  ID of the corresponding history record.
        chart_path: Relative path of the saved chart snapshot.
        chart_type: Chart generation type.
    """

    conn = connect()

    try:
        with conn.cursor() as cursor:
            cursor.execute(
                f"""
                INSERT INTO `{CHART_HISTORY_TABLE}` (
                    `record_id`,
                    `chart_path`,
                    `chart_type`,
                    `generated_at`
                )
                VALUES (%s, %s, %s, %s)
                """,
                (
                    record_id,
                    chart_path,
                    chart_type,
                    datetime.now(),
                ),
            )

        # Commit the chart metadata after a successful insert
        conn.commit()

    except Exception:
        conn.rollback()
        raise

    finally:
        conn.close()


def insert_export_record(
    file_name: str,
    export_format: str,
    content_size: int,
) -> None:
    """
    Insert successful export metadata into the export_history table.

    Args:
        file_name:     Exported file name.
        export_format: File format, such as md, html, json, or txt.
        content_size:  Exported file size in bytes.
    """

    conn = connect()

    try:
        with conn.cursor() as cursor:
            cursor.execute(
                f"""
                INSERT INTO `{EXPORT_HISTORY_TABLE}` (
                    `file_name`,
                    `format`,
                    `content_size`,
                    `exported_at`
                )
                VALUES (%s, %s, %s, %s)
                """,
                (
                    file_name,
                    export_format,
                    content_size,
                    datetime.now(),
                ),
            )

        # Commit the export metadata after a successful insert
        conn.commit()

    except Exception:
        conn.rollback()
        raise

    finally:
        conn.close()