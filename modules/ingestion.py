"""
ingestion.py — Virtual CA Data Ingestion Module
================================================
Responsibilities:
  - Accept file upload (CSV / Excel) OR load a preloaded demo dataset
  - Auto-detect file type and layout (single-sheet vs multi-sheet)
  - Detect sheet identity by keyword matching (flexible naming)
  - Validate required columns and year columns exist
  - Raise structured IngestionError with clear human-readable messages
  - Return a standardised IngestionResult containing:
      {
        "income":   pd.DataFrame | None,
        "balance":  pd.DataFrame | None,
        "cashflow": pd.DataFrame | None,
      }
      plus a warnings list for soft issues (e.g. missing cashflow sheet)

Raises:
  IngestionError  — hard failures that prevent any further processing
  (missing sheets produce a warning, not an error)
"""

import os
import re
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Union

import numpy as np
import pandas as pd

# ── Logging ───────────────────────────────────────────────────────────────────
logger = logging.getLogger(__name__)

# ── Constants ─────────────────────────────────────────────────────────────────

MAX_FILE_SIZE_BYTES = 5 * 1024 * 1024          # 5 MB hard limit

ALLOWED_EXTENSIONS = {".xlsx", ".xls", ".csv"}

DEMO_FILES = {
    "healthy":    "demo_healthy_company.xlsx",
    "distressed": "demo_distressed_company.xlsx",
    "recovering": "demo_recovering_company.xlsx",
}

# Keyword sets used to identify which sheet/section belongs to which statement.
# Matching is done on lowercased, stripped sheet names and column names.
SHEET_KEYWORDS = {
    "income": [
        "income", "profit", "loss", "p&l", "pnl",
        "revenue", "earnings", "income statement",
    ],
    "balance": [
        "balance", "balance sheet", "financial position",
        "assets", "liabilities", "equity",
    ],
    "cashflow": [
        "cash", "cashflow", "cash flow", "cash flows",
        "cash flow statement", "cfs",
    ],
}

# Minimum required row-label keywords per statement type.
# At least ONE keyword from each list must appear somewhere in column-A labels.
REQUIRED_ROW_KEYWORDS = {
    "income": [
        ["revenue", "sales", "turnover", "income"],
        ["cost", "cogs", "expense", "expenditure"],
    ],
    "balance": [
        ["asset", "cash", "receivable", "inventory"],
        ["liabilit", "payable", "debt", "loan"],
    ],
    "cashflow": [
        ["operating", "operations", "cfo", "net income", "net profit"],
    ],
}

# Regex to detect year columns (4-digit years between 2000–2099)
# Uses lookahead/lookbehind instead of \b so it matches inside prefixes like FY2020
YEAR_REGEX = re.compile(r"(?<!\d)(20\d{2})(?!\d)")


# ── Custom Exception ──────────────────────────────────────────────────────────

class IngestionError(Exception):
    """
    Raised for hard failures during ingestion.
    The message is safe to display directly in the UI.
    """
    pass


# ── Result Container ──────────────────────────────────────────────────────────

@dataclass
class IngestionResult:
    """
    Holds the output of a successful (or partially successful) ingestion run.

    Attributes
    ----------
    data : dict
        Keys: "income", "balance", "cashflow"
        Values: pd.DataFrame (standardised) or None if sheet was not found.
    warnings : list[str]
        Non-fatal issues (e.g. cashflow sheet missing, extra columns ignored).
    source : str
        Human-readable description of the data source.
    years : list[str]
        Year columns detected across all loaded statements.
    """
    data:     dict  = field(default_factory=dict)
    warnings: list  = field(default_factory=list)
    source:   str   = ""
    years:    list  = field(default_factory=list)

    def has(self, key: str) -> bool:
        return self.data.get(key) is not None

    def available(self) -> list:
        return [k for k, v in self.data.items() if v is not None]


# ── Public API ────────────────────────────────────────────────────────────────

def load_demo(profile: str, demo_dir: str = None) -> IngestionResult:
    """
    Load one of the three prebuilt demo datasets.

    Parameters
    ----------
    profile  : "healthy" | "distressed" | "recovering"
    demo_dir : path to folder containing demo xlsx files.
               Defaults to  <this file's dir>/../data/demo/

    Returns
    -------
    IngestionResult
    """
    if profile not in DEMO_FILES:
        raise IngestionError(
            f"Unknown demo profile '{profile}'. "
            f"Choose from: {list(DEMO_FILES.keys())}"
        )

    if demo_dir is None:
        demo_dir = Path(__file__).parent.parent / "data" / "demo"

    path = Path(demo_dir) / DEMO_FILES[profile]

    if not path.exists():
        raise IngestionError(
            f"Demo file not found at '{path}'. "
            "Ensure the data/demo/ folder contains the demo xlsx files."
        )

    logger.info("Loading demo dataset: %s", path)
    return _ingest_excel(path, source=f"Demo — {profile.capitalize()} Company")


def load_upload(file: Union[str, Path, IO], filename: str = None) -> IngestionResult:
    """
    Load a user-uploaded file (Excel or CSV).

    Parameters
    ----------
    file     : file path, Path object, or a file-like object (e.g. Streamlit UploadedFile)
    filename : original filename — required when `file` is a file-like object
               so we can determine the extension.

    Returns
    -------
    IngestionResult
    """
    # ── Resolve filename & extension ─────────────────────────────────────────
    if isinstance(file, (str, Path)):
        path = Path(file)
        filename = filename or path.name
        ext = path.suffix.lower()
        _validate_file_on_disk(path)
    else:
        # File-like object (Streamlit UploadedFile, BytesIO, etc.)
        if not filename:
            raise IngestionError(
                "A filename must be provided when passing a file-like object."
            )
        ext = Path(filename).suffix.lower()
        _validate_filelike_size(file, filename)

    _validate_extension(ext, filename)

    logger.info("Ingesting uploaded file: %s (ext=%s)", filename, ext)

    if ext == ".csv":
        return _ingest_csv(file, source=f"Upload — {filename}")
    else:
        return _ingest_excel(file, source=f"Upload — {filename}")


# ── Validation Helpers ────────────────────────────────────────────────────────

def _validate_extension(ext: str, filename: str):
    if ext not in ALLOWED_EXTENSIONS:
        raise IngestionError(
            f"Unsupported file type '{ext}' in '{filename}'. "
            f"Please upload a .xlsx, .xls, or .csv file."
        )


def _validate_file_on_disk(path: Path):
    if not path.exists():
        raise IngestionError(f"File not found: '{path}'")
    size = path.stat().st_size
    if size > MAX_FILE_SIZE_BYTES:
        raise IngestionError(
            f"File '{path.name}' is {size / 1024 / 1024:.1f} MB — "
            f"exceeds the 5 MB limit. Please reduce the file size and re-upload."
        )


def _validate_filelike_size(file: IO, filename: str):
    # Seek to end to measure size without reading content
    try:
        current = file.tell()
        file.seek(0, 2)
        size = file.tell()
        file.seek(current)           # reset to where it was
        if size > MAX_FILE_SIZE_BYTES:
            raise IngestionError(
                f"File '{filename}' is {size / 1024 / 1024:.1f} MB — "
                f"exceeds the 5 MB limit."
            )
    except (AttributeError, OSError):
        # Some file-like objects don't support seek — skip size check
        logger.warning("Could not determine file size for '%s'; skipping size check.", filename)


# ── CSV Ingestion ─────────────────────────────────────────────────────────────

def _ingest_csv(file, source: str) -> IngestionResult:
    """
    CSV files are assumed to contain ONE statement only.
    We attempt to identify which statement it is via keyword matching.
    The result will have at most one non-None key in .data.
    """
    try:
        df = pd.read_csv(file)
    except Exception as e:
        raise IngestionError(f"Could not parse CSV file: {e}")

    if df.empty:
        raise IngestionError("The uploaded CSV file is empty.")

    df = _standardise_df(df)
    _validate_not_all_null(df, "CSV file")
    _validate_year_columns(df, "CSV file")

    # Identify statement type from column names / first column values
    stmt_type = _identify_statement_from_df(df)

    warnings = []
    if stmt_type is None:
        stmt_type = "income"   # default fallback
        warnings.append(
            "Could not identify statement type from CSV columns. "
            "Loaded as Income Statement by default."
        )

    result_data = {"income": None, "balance": None, "cashflow": None}
    result_data[stmt_type] = df

    missing = [k for k, v in result_data.items() if v is None]
    if missing:
        warnings.append(
            f"CSV upload contains only the {stmt_type.replace('cashflow','cash flow').title()} "
            f"statement. Missing: {', '.join(missing)}. "
            "Some analysis features will be limited."
        )

    years = _extract_years(df)
    logger.info("CSV ingested as '%s' | years: %s", stmt_type, years)

    return IngestionResult(
        data=result_data,
        warnings=warnings,
        source=source,
        years=years,
    )


# ── Excel Ingestion ───────────────────────────────────────────────────────────

def _ingest_excel(file, source: str) -> IngestionResult:
    """
    Handles both multi-sheet (one statement per sheet) and
    single-sheet (all statements stacked) Excel files.
    """
    try:
        xl = pd.ExcelFile(file)
    except Exception as e:
        raise IngestionError(f"Could not open Excel file: {e}")

    sheet_names = [s for s in xl.sheet_names if s.lower() != "readme"]
    logger.info("Excel sheets found: %s", sheet_names)

    if len(sheet_names) == 0:
        raise IngestionError(
            "The Excel file has no usable sheets (only a README sheet was found)."
        )

    # ── Multi-sheet path ──────────────────────────────────────────────────────
    if len(sheet_names) >= 2:
        return _ingest_multisheet_excel(xl, sheet_names, source)

    # ── Single-sheet path ─────────────────────────────────────────────────────
    return _ingest_singlesheet_excel(xl, sheet_names[0], source)


def _ingest_multisheet_excel(xl: pd.ExcelFile, sheet_names: list, source: str) -> IngestionResult:
    """
    Each sheet is one financial statement.
    Match sheets to statement types by keyword scoring.
    """
    warnings = []
    result_data = {"income": None, "balance": None, "cashflow": None}
    all_years = set()

    # Score every sheet against every statement type
    sheet_scores = {}
    raw_dfs = {}

    for sname in sheet_names:
        try:
            df = xl.parse(sname, header=None)
        except Exception as e:
            warnings.append(f"Could not read sheet '{sname}': {e}")
            continue

        if df.empty or df.shape[0] < 2:
            warnings.append(f"Sheet '{sname}' is empty or has fewer than 2 rows — skipped.")
            continue

        df = _promote_header(df)              # make first non-empty row the header
        df = _standardise_df(df)
        raw_dfs[sname] = df
        sheet_scores[sname] = _score_sheet(sname, df)

    # Greedy best-match assignment (highest score wins, no double-assignment)
    assigned = {}
    used_types = set()

    for stmt_type in ("income", "balance", "cashflow"):
        best_sheet = None
        best_score = 0
        for sname, scores in sheet_scores.items():
            if sname in assigned:
                continue
            if scores.get(stmt_type, 0) > best_score:
                best_score = scores.get(stmt_type, 0)
                best_sheet = sname
        if best_sheet and best_score > 0:
            assigned[best_sheet] = stmt_type
            used_types.add(stmt_type)

    # Populate result
    for sname, stmt_type in assigned.items():
        df = raw_dfs[sname]
        try:
            _validate_not_all_null(df, f"sheet '{sname}'")
            _validate_year_columns(df, f"sheet '{sname}'")
            _validate_required_rows(df, stmt_type, f"sheet '{sname}'")
        except IngestionError as e:
            warnings.append(str(e) + " — sheet skipped.")
            continue

        result_data[stmt_type] = df
        all_years.update(_extract_years(df))
        logger.info("Sheet '%s' → %s | years: %s", sname, stmt_type, _extract_years(df))

    # Warn about missing statements (soft)
    for stmt_type in ("income", "balance", "cashflow"):
        if result_data[stmt_type] is None:
            warnings.append(
                f"No sheet could be identified as the "
                f"{'Cash Flow' if stmt_type == 'cashflow' else stmt_type.title()} Statement. "
                f"Related analysis will be skipped."
            )

    _raise_if_nothing_loaded(result_data)

    return IngestionResult(
        data=result_data,
        warnings=warnings,
        source=source,
        years=sorted(all_years),
    )


def _ingest_singlesheet_excel(xl: pd.ExcelFile, sheet_name: str, source: str) -> IngestionResult:
    """
    Single-sheet Excel: try to split stacked statements by detecting
    section headers (rows where first column matches a statement keyword
    and numeric columns are mostly empty).
    """
    warnings = []

    try:
        df_raw = xl.parse(sheet_name, header=None)
    except Exception as e:
        raise IngestionError(f"Could not read sheet '{sheet_name}': {e}")

    if df_raw.empty:
        raise IngestionError(f"Sheet '{sheet_name}' is empty.")

    # Attempt to split into sub-sections
    sections = _split_stacked_sheet(df_raw)

    result_data = {"income": None, "balance": None, "cashflow": None}
    all_years = set()

    if sections:
        for stmt_type, df_section in sections.items():
            df_section = _standardise_df(df_section)
            try:
                _validate_not_all_null(df_section, f"section '{stmt_type}'")
                _validate_year_columns(df_section, f"section '{stmt_type}'")
            except IngestionError as e:
                warnings.append(str(e) + " — section skipped.")
                continue
            result_data[stmt_type] = df_section
            all_years.update(_extract_years(df_section))
            logger.info("Single-sheet section → %s", stmt_type)
    else:
        # Can't split — treat whole sheet as unknown, try to identify
        df = _promote_header(df_raw)
        df = _standardise_df(df)
        try:
            _validate_not_all_null(df, f"sheet '{sheet_name}'")
            _validate_year_columns(df, f"sheet '{sheet_name}'")
        except IngestionError as e:
            # Wrap as nothing-loaded error for single-sheet files
            raise IngestionError(
                "No valid financial statements could be loaded from this file. "
                f"Detail: {e}"
            )

        stmt_type = _identify_statement_from_df(df) or "income"
        result_data[stmt_type] = df
        all_years.update(_extract_years(df))
        warnings.append(
            f"Single-sheet file — loaded as {stmt_type.title()} Statement. "
            "For full analysis, provide a file with one sheet per statement."
        )

    for stmt_type in ("income", "balance", "cashflow"):
        if result_data[stmt_type] is None:
            warnings.append(
                f"Could not find {'Cash Flow' if stmt_type == 'cashflow' else stmt_type.title()} "
                f"Statement in sheet '{sheet_name}'. Related analysis will be skipped."
            )

    _raise_if_nothing_loaded(result_data)

    return IngestionResult(
        data=result_data,
        warnings=warnings,
        source=source,
        years=sorted(all_years),
    )


# ── Sheet Splitting (stacked single-sheet) ────────────────────────────────────

def _split_stacked_sheet(df_raw: pd.DataFrame) -> dict:
    """
    Detects section-break rows (where col-0 matches a statement keyword
    and the rest of the row is mostly empty) and splits the sheet.

    Returns dict { stmt_type: sub_dataframe } or {} if splitting fails.
    """
    col0 = df_raw.iloc[:, 0].astype(str).str.lower().str.strip()
    section_rows = {}

    for i, val in enumerate(col0):
        for stmt_type, keywords in SHEET_KEYWORDS.items():
            if any(kw in val for kw in keywords):
                # Check rest of row is mostly empty (section header row)
                rest = df_raw.iloc[i, 1:]
                if rest.isnull().sum() >= len(rest) * 0.7:
                    if stmt_type not in section_rows:
                        section_rows[stmt_type] = i

    if len(section_rows) < 2:
        return {}

    sorted_sections = sorted(section_rows.items(), key=lambda x: x[1])
    result = {}

    for idx, (stmt_type, start_row) in enumerate(sorted_sections):
        end_row = sorted_sections[idx + 1][1] if idx + 1 < len(sorted_sections) else len(df_raw)
        sub = df_raw.iloc[start_row:end_row].reset_index(drop=True)
        sub = _promote_header(sub)
        result[stmt_type] = sub

    return result


# ── Standardisation ───────────────────────────────────────────────────────────

def _promote_header(df: pd.DataFrame) -> pd.DataFrame:
    """
    Find the first row that looks like a header (contains year-like values
    or the word 'year' / a recognisable label) and promote it.
    """
    for i in range(min(5, len(df))):
        row = df.iloc[i].astype(str)
        # Row qualifies as header if it has a year OR a label like 'Item'/'Description'
        has_year  = row.str.extract(r"(20\d{2})").notna().any(axis=None)
        has_label = row.str.lower().str.strip().isin(
            ["item", "description", "line item", "particulars", "account"]
        ).any()
        if has_year or has_label:
            new_df = df.iloc[i + 1:].copy()
            new_df.columns = df.iloc[i].values
            new_df = new_df.reset_index(drop=True)
            return new_df
    return df


def _standardise_df(df: pd.DataFrame) -> pd.DataFrame:
    """
    - Rename first column to 'label'
    - Convert string numbers ("1,200,000" / "(500)") to floats
    - Drop rows where label is fully empty
    - Keep only label + numeric/year columns
    """
    df = df.copy()

    # Rename first column to 'label'
    cols = list(df.columns)
    cols[0] = "label"
    df.columns = cols

    # Drop rows with no label
    df = df[df["label"].notna()].copy()
    df["label"] = df["label"].astype(str).str.strip()
    df = df[df["label"] != ""].reset_index(drop=True)

    # Clean numeric columns
    for col in df.columns[1:]:
        df[col] = df[col].apply(_coerce_numeric)

    # Drop columns that are entirely NaN after coercion (except label)
    non_label = df.columns[1:]
    all_null = non_label[df[non_label].isnull().all()]
    df = df.drop(columns=all_null)

    return df


def _coerce_numeric(val):
    """
    Convert financial string representations to float.
    Handles: "1,200,000"  "(500)"  "1.2M"  "-500"  empty strings
    """
    if pd.isnull(val):
        return np.nan
    if isinstance(val, (int, float)):
        return float(val)
    s = str(val).strip().replace(",", "").replace(" ", "")
    if s in ("", "-", "–", "—", "n/a", "N/A", "nil"):
        return np.nan
    # Parentheses = negative  e.g. "(500)" → -500
    if s.startswith("(") and s.endswith(")"):
        s = "-" + s[1:-1]
    # Handle M/K suffixes
    if s.endswith("M") or s.endswith("m"):
        try:
            return float(s[:-1]) * 1_000_000
        except ValueError:
            pass
    if s.endswith("K") or s.endswith("k"):
        try:
            return float(s[:-1]) * 1_000
        except ValueError:
            pass
    try:
        return float(s)
    except ValueError:
        return np.nan


# ── Scoring & Identification ──────────────────────────────────────────────────

def _score_sheet(sheet_name: str, df: pd.DataFrame) -> dict:
    """
    Score a sheet against each statement type.
    Uses both the sheet name and row labels in column-A.
    Returns dict { stmt_type: score (int) }.
    """
    scores = {k: 0 for k in SHEET_KEYWORDS}
    sname_lower = sheet_name.lower().strip()

    # Score from sheet name
    for stmt_type, keywords in SHEET_KEYWORDS.items():
        for kw in keywords:
            if kw in sname_lower:
                scores[stmt_type] += 3   # sheet name match = strong signal

    # Score from row labels in column-A
    labels = df["label"].str.lower().str.strip().tolist()
    label_blob = " ".join(labels)

    for stmt_type, keyword_groups in REQUIRED_ROW_KEYWORDS.items():
        for group in keyword_groups:
            if any(kw in label_blob for kw in group):
                scores[stmt_type] += 2

    return scores


def _identify_statement_from_df(df: pd.DataFrame) -> str | None:
    """
    Identify statement type from a dataframe's column names + row labels.
    Returns stmt_type string or None.
    """
    scores = _score_sheet("", df)
    # Also score from column names
    col_blob = " ".join(str(c).lower() for c in df.columns)
    for stmt_type, keywords in SHEET_KEYWORDS.items():
        for kw in keywords:
            if kw in col_blob:
                scores[stmt_type] += 2

    best = max(scores, key=scores.get)
    return best if scores[best] > 0 else None


# ── Validation ────────────────────────────────────────────────────────────────

def _validate_not_all_null(df: pd.DataFrame, location: str):
    numeric_cols = df.columns[1:]
    if len(numeric_cols) == 0:
        raise IngestionError(
            f"{location} has no numeric columns. "
            "Ensure your file has year columns with financial values."
        )
    # Coerce everything to float to handle mixed types
    numeric_df = df[numeric_cols].apply(pd.to_numeric, errors="coerce")
    if numeric_df.isnull().all(axis=None):
        raise IngestionError(
            f"{location} contains no numeric values — all data cells are empty or null. "
            "Please check the file content."
        )
    # Check if all non-null values are zero
    numeric_vals = numeric_df.values.flatten().astype(float)
    non_null = numeric_vals[~np.isnan(numeric_vals)]
    if len(non_null) > 0 and np.all(non_null == 0):
        raise IngestionError(
            f"{location} contains only zeros across all value columns. "
            "This may indicate a formatting issue. "
            "Please verify the file contains real financial data."
        )


def _validate_year_columns(df: pd.DataFrame, location: str):
    """
    At least one column (excluding 'label') must look like a year (20xx).
    """
    year_cols = [c for c in df.columns[1:] if YEAR_REGEX.search(str(c))]
    if not year_cols:
        raise IngestionError(
            f"{location} has no detectable year columns. "
            "Column headers should contain 4-digit years like 2020, 2021, etc. "
            f"Columns found: {list(df.columns[1:])}"
        )


def _validate_required_rows(df: pd.DataFrame, stmt_type: str, location: str):
    """
    Soft keyword check — warns in log but does NOT raise.
    (Hard row validation is the job of preprocessing.py)
    """
    label_blob = " ".join(df["label"].str.lower().str.strip().tolist())
    for group in REQUIRED_ROW_KEYWORDS.get(stmt_type, []):
        if not any(kw in label_blob for kw in group):
            logger.warning(
                "%s identified as '%s' but none of %s found in row labels.",
                location, stmt_type, group
            )


def _raise_if_nothing_loaded(result_data: dict):
    if all(v is None for v in result_data.values()):
        raise IngestionError(
            "No valid financial statements could be loaded from this file. "
            "Please ensure the file contains at least one of: "
            "Income Statement, Balance Sheet, or Cash Flow Statement "
            "with valid year columns and numeric values."
        )


# ── Utility ───────────────────────────────────────────────────────────────────

def _extract_years(df: pd.DataFrame) -> list:
    """Return sorted list of year strings found in column headers.
    Handles plain years (2020), prefixed (FY2020, FY 2020), and integer columns.
    """
    years = []
    for col in df.columns[1:]:
        m = YEAR_REGEX.search(str(col))
        if m:
            years.append(m.group(1))
    return sorted(set(years))


def summarise(result: IngestionResult) -> str:
    """
    Return a concise human-readable summary of an IngestionResult.
    Useful for logging and Streamlit display.
    """
    lines = [
        f"Source  : {result.source}",
        f"Loaded  : {', '.join(result.available()) or 'none'}",
        f"Years   : {', '.join(result.years) or 'unknown'}",
    ]
    if result.warnings:
        lines.append("Warnings:")
        for w in result.warnings:
            lines.append(f"  ⚠  {w}")
    return "\n".join(lines)
