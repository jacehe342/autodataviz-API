# web/route_upload.py
"""
API routes for dataset upload and deletion.

Supported formats:
  - CSV
  - XLSX
  - XLS
  - JSON

All comments and display text are in English.
"""

import os
import json
import uuid
import html
from pathlib import Path

import pandas as pd
from fastapi import APIRouter, UploadFile, File
from fastapi.responses import HTMLResponse

from database.records import insert_dataset_record

router = APIRouter()

# Create upload directory if it does not exist
UPLOAD_DIR = Path("uploads")
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

# Sidecar file that remembers the original name of the active dataset
DATASET_NAME_FILE = UPLOAD_DIR / "active_dataset_name.txt"

# Sidecar file that remembers the extension of the active dataset
DATASET_EXTENSION_FILE = UPLOAD_DIR / "active_dataset_extension.txt"

# Supported dataset file formats
ALLOWED_EXTENSIONS = {".csv", ".xlsx", ".xls", ".json"}

# Maximum upload size: 50 MB
MAX_UPLOAD_SIZE = 50 * 1024 * 1024


def get_active_dataset_path() -> str:
    """Return the actual path of the currently active dataset."""

    try:
        with DATASET_EXTENSION_FILE.open("r", encoding="utf-8") as f:
            extension = f.read().strip().lower()

        if extension not in ALLOWED_EXTENSIONS:
            raise ValueError("Invalid dataset extension")

        file_path = UPLOAD_DIR / f"active_dataset{extension}"

        if file_path.is_file():
            return str(file_path)

    except (OSError, ValueError):
        pass

    # Backward compatibility with the original fixed storage path
    return str(UPLOAD_DIR / "active_dataset.xlsx")


def get_active_dataset_extension() -> str:
    """Return the extension of the currently active dataset."""
    return Path(get_active_dataset_path()).suffix.lower()


def get_active_dataset_name() -> str:
    """
    Return the original name of the currently active dataset.

    Falls back to the fixed storage name when no metadata is available.
    """

    try:
        with DATASET_NAME_FILE.open("r", encoding="utf-8") as f:
            name = f.read().strip()

            if name:
                return Path(name).name

    except OSError:
        pass

    return Path(get_active_dataset_path()).name


def _load_dataset_for_metadata(file_path: Path, extension: str):
    """Load the dataset to collect its dimensions and column names."""

    if extension == ".csv":
        return pd.read_csv(file_path)

    elif extension in {".xlsx", ".xls"}:
        return pd.read_excel(file_path)

    elif extension == ".json":
        try:
            return pd.read_json(file_path)

        except ValueError:
            with file_path.open("r", encoding="utf-8-sig") as f:
                data = json.load(f)

            if isinstance(data, list):
                return pd.DataFrame(data)

            elif isinstance(data, dict):
                records = data.get("data", data.get("records"))

                if isinstance(records, list):
                    return pd.DataFrame(records)

                return pd.DataFrame(data)

    raise ValueError("Unsupported dataset format")


def validate_dataset(file_path: Path, extension: str) -> bool:
    """Validate the uploaded dataset using pandas."""

    try:
        if extension == ".csv":
            pd.read_csv(file_path, nrows=5)

        elif extension in {".xlsx", ".xls"}:
            pd.read_excel(file_path, nrows=5)

        elif extension == ".json":
            try:
                pd.read_json(file_path)

            except ValueError:
                with file_path.open("r", encoding="utf-8-sig") as f:
                    data = json.load(f)

                if not isinstance(data, (list, dict)):
                    return False

        else:
            return False

        return True

    except Exception:
        return False


@router.post("/upload", response_class=HTMLResponse)
async def upload_file(file: UploadFile = File(...)):
    """Save uploaded dataset and return UI preview."""

    original_name = Path(file.filename or "dataset").name
    extension = Path(original_name).suffix.lower()

    # Check whether the uploaded file format is supported
    if extension not in ALLOWED_EXTENSIONS:
        return HTMLResponse(
            "<div class='text-red-500 p-4'>Unsupported file format.</div>",
            status_code=400,
        )

    # Save the uploaded file to a temporary path first
    temp_path = UPLOAD_DIR / f".upload_{uuid.uuid4().hex}{extension}"

    try:
        size = 0

        # Read and save the uploaded file in chunks
        with temp_path.open("wb") as buffer:
            while True:
                chunk = await file.read(1024 * 1024)

                if not chunk:
                    break

                size += len(chunk)

                # Prevent excessively large uploads
                if size > MAX_UPLOAD_SIZE:
                    return HTMLResponse(
                        "<div class='text-red-500 p-4'>File exceeds 50 MB.</div>",
                        status_code=400,
                    )

                buffer.write(chunk)

        # Reject empty files
        if size == 0:
            return HTMLResponse(
                "<div class='text-red-500 p-4'>Empty file.</div>",
                status_code=400,
            )

        # Validate the uploaded dataset before replacing the active file
        if not validate_dataset(temp_path, extension):
            return HTMLResponse(
                "<div class='text-red-500 p-4'>Invalid dataset file.</div>",
                status_code=400,
            )

        # Extract dataset information for the database record
        dataset = _load_dataset_for_metadata(temp_path, extension)

        row_count = len(dataset.index)
        column_count = len(dataset.columns)
        column_names = [str(column) for column in dataset.columns]

        # Save the uploaded file using its actual extension
        active_filename = f"active_dataset{extension}"
        active_path = UPLOAD_DIR / active_filename

        os.replace(temp_path, active_path)

        # Remove old active datasets with other extensions
        for old_extension in ALLOWED_EXTENSIONS:
            old_path = UPLOAD_DIR / f"active_dataset{old_extension}"

            if old_path != active_path:
                old_path.unlink(missing_ok=True)

        # Remember the original file name so history records can display it
        DATASET_NAME_FILE.write_text(
            original_name,
            encoding="utf-8",
        )

        # Remember the actual extension for the analysis module
        DATASET_EXTENSION_FILE.write_text(
            extension,
            encoding="utf-8",
        )

        # Save uploaded dataset metadata into MySQL
        try:
            insert_dataset_record(
                name=original_name,
                stored_path=str(active_path),
                file_size=size,
                row_count=row_count,
                column_count=column_count,
                column_names=column_names,
            )

        except Exception as exc:
            # Database recording must not interrupt the upload operation
            print(f"[datasets] Failed to save dataset metadata: {exc}")

        # Escape the original filename before displaying it in HTML
        safe_filename = html.escape(original_name)
        safe_extension = html.escape(extension.upper())

        return HTMLResponse(f"""
        <div class="bg-green-50 border border-green-200 text-green-700 p-4 rounded-xl">
            <p class="font-semibold">File uploaded successfully!</p>
            <p class="text-xs text-green-600 mt-1">
                Filename: {safe_filename}
            </p>
            <p class="text-xs mt-1">
                Format: {safe_extension}
            </p>
            <p class="text-xs mt-1">
                Rows: {row_count} | Columns: {column_count}
            </p>
        </div>
        """)

    finally:
        # Remove the temporary file if it still exists
        temp_path.unlink(missing_ok=True)

        # Close the uploaded file
        await file.close()


@router.post("/delete", response_class=HTMLResponse)
async def delete_file():
    """Remove the active dataset from the server."""

    # Remove all supported active dataset formats
    for extension in ALLOWED_EXTENSIONS:
        file_path = UPLOAD_DIR / f"active_dataset{extension}"
        file_path.unlink(missing_ok=True)

    # Remove the dataset metadata sidecar files
    DATASET_NAME_FILE.unlink(missing_ok=True)
    DATASET_EXTENSION_FILE.unlink(missing_ok=True)

    return """
    <div class="border border-gray-200 rounded-lg h-96 flex flex-col items-center justify-center bg-gray-50 text-gray-400">
        <p class="text-sm">Dataset cleared. Upload a new file to start.</p>
    </div>
    """
