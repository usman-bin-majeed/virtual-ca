"""
test_ingestion.py — Test Suite for ingestion.py
================================================
Run with:  pytest tests/test_ingestion.py -v
"""

import io
import os
import sys
import pytest
import numpy as np
import pandas as pd
from pathlib import Path
from openpyxl import Workbook

# ── Path setup ────────────────────────────────────────────────────────────────
sys.path.insert(0, str(Path(__file__).parent.parent / "modules"))
from ingestion import (
    load_demo, load_upload, IngestionError, IngestionResult,
    _coerce_numeric, _standardise_df, _extract_years, _promote_header,
    DEMO_FILES,
)

DEMO_DIR = Path(__file__).parent.parent / "data" / "demo"


# ═══════════════════════════════════════════════════════════════════════════════
# HELPERS — Build in-memory Excel files for testing
# ═══════════════════════════════════════════════════════════════════════════════

def _make_excel_bytes(sheets: dict) -> io.BytesIO:
    """
    sheets = { "Sheet Name": pd.DataFrame }
    Returns a BytesIO of a valid .xlsx file.
    """
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        for name, df in sheets.items():
            df.to_excel(writer, sheet_name=name, index=False)
    buf.seek(0)
    return buf


def _make_good_income_df():
    return pd.DataFrame({
        "label":    ["Revenue", "Cost of Goods Sold", "Gross Profit",
                     "Operating Expenses", "Net Income"],
        "2020":     [5200, 2860, 2340, 780, 832],
        "2021":     [5980, 3230, 2750, 860, 996],
        "2022":     [6850, 3630, 3220, 960, 1206],
        "2023":     [7820, 4080, 3740, 1050, 1395],
        "2024":     [8900, 4630, 4270, 1160, 1645],
    })


def _make_good_balance_df():
    return pd.DataFrame({
        "label":    ["Cash & Equivalents", "Accounts Receivable",
                     "Total Assets", "Accounts Payable",
                     "Long-term Debt", "Total Equity"],
        "2020":     [620, 480, 2090, 310, 800, 1590],
        "2021":     [720, 540, 2400, 345, 720, 1895],
        "2022":     [870, 610, 2755, 385, 640, 2290],
        "2023":     [1040, 690, 3155, 430, 560, 2720],
        "2024":     [1250, 780, 3615, 480, 480, 3215],
    })


def _make_good_cashflow_df():
    return pd.DataFrame({
        "label":    ["Net Income", "Depreciation (add)",
                     "Cash from Operations", "Capital Expenditure",
                     "Free Cash Flow"],
        "2020":     [832, 150, 917, -250, 667],
        "2021":     [996, 160, 1081, -260, 821],
        "2022":     [1206, 175, 1276, -280, 996],
        "2023":     [1395, 190, 1500, -300, 1200],
        "2024":     [1645, 210, 1765, -320, 1445],
    })


# ═══════════════════════════════════════════════════════════════════════════════
# GROUP 1 — Demo Dataset Loading
# ═══════════════════════════════════════════════════════════════════════════════

class TestLoadDemo:

    def test_load_healthy_demo(self):
        result = load_demo("healthy", demo_dir=DEMO_DIR)
        assert isinstance(result, IngestionResult)
        assert result.has("income")
        assert result.has("balance")
        assert result.has("cashflow")
        assert len(result.years) > 0

    def test_load_distressed_demo(self):
        result = load_demo("distressed", demo_dir=DEMO_DIR)
        assert result.has("income")
        assert result.has("balance")

    def test_load_recovering_demo(self):
        result = load_demo("recovering", demo_dir=DEMO_DIR)
        assert result.has("income")
        assert "recovering" in result.source.lower()

    def test_demo_years_are_correct(self):
        result = load_demo("healthy", demo_dir=DEMO_DIR)
        assert "2020" in result.years
        assert "2024" in result.years
        assert len(result.years) == 5

    def test_invalid_profile_raises(self):
        with pytest.raises(IngestionError, match="Unknown demo profile"):
            load_demo("nonexistent", demo_dir=DEMO_DIR)

    def test_missing_demo_dir_raises(self):
        with pytest.raises(IngestionError, match="Demo file not found"):
            load_demo("healthy", demo_dir="/nonexistent/path/")

    def test_all_demo_dataframes_have_label_column(self):
        for profile in DEMO_FILES:
            result = load_demo(profile, demo_dir=DEMO_DIR)
            for key in result.available():
                assert "label" in result.data[key].columns, \
                    f"Missing 'label' column in {profile}/{key}"

    def test_demo_result_source_string(self):
        result = load_demo("healthy", demo_dir=DEMO_DIR)
        assert "Demo" in result.source
        assert "Healthy" in result.source


# ═══════════════════════════════════════════════════════════════════════════════
# GROUP 2 — File Type & Size Validation
# ═══════════════════════════════════════════════════════════════════════════════

class TestFileValidation:

    def test_wrong_extension_raises(self):
        buf = io.BytesIO(b"fake content")
        with pytest.raises(IngestionError, match="Unsupported file type"):
            load_upload(buf, filename="report.docx")

    def test_pdf_extension_raises(self):
        buf = io.BytesIO(b"fake content")
        with pytest.raises(IngestionError, match="Unsupported file type"):
            load_upload(buf, filename="financials.pdf")

    def test_txt_extension_raises(self):
        buf = io.BytesIO(b"fake content")
        with pytest.raises(IngestionError, match="Unsupported file type"):
            load_upload(buf, filename="data.txt")

    def test_file_too_large_raises(self):
        # Create a file-like object that reports > 5MB
        large_data = b"x" * (5 * 1024 * 1024 + 1)
        buf = io.BytesIO(large_data)
        with pytest.raises(IngestionError, match="exceeds the 5 MB limit"):
            load_upload(buf, filename="big_file.xlsx")

    def test_file_exactly_5mb_raises(self):
        data = b"x" * (5 * 1024 * 1024 + 100)
        buf = io.BytesIO(data)
        with pytest.raises(IngestionError, match="exceeds the 5 MB limit"):
            load_upload(buf, filename="edge.xlsx")

    def test_missing_filename_for_filelike_raises(self):
        buf = io.BytesIO(b"data")
        with pytest.raises(IngestionError, match="filename must be provided"):
            load_upload(buf)   # no filename kwarg

    def test_nonexistent_path_raises(self):
        with pytest.raises(IngestionError, match="File not found"):
            load_upload("/tmp/does_not_exist_12345.xlsx")


# ═══════════════════════════════════════════════════════════════════════════════
# GROUP 3 — Multi-Sheet Excel (happy path)
# ═══════════════════════════════════════════════════════════════════════════════

class TestMultiSheetExcel:

    def test_three_sheets_all_loaded(self):
        buf = _make_excel_bytes({
            "Income Statement":    _make_good_income_df(),
            "Balance Sheet":       _make_good_balance_df(),
            "Cash Flow Statement": _make_good_cashflow_df(),
        })
        result = load_upload(buf, filename="test.xlsx")
        assert result.has("income")
        assert result.has("balance")
        assert result.has("cashflow")

    def test_years_extracted_correctly(self):
        buf = _make_excel_bytes({
            "Income Statement": _make_good_income_df(),
            "Balance Sheet":    _make_good_balance_df(),
        })
        result = load_upload(buf, filename="test.xlsx")
        assert set(result.years) == {"2020", "2021", "2022", "2023", "2024"}

    def test_flexible_sheet_name_income(self):
        buf = _make_excel_bytes({
            "P&L":          _make_good_income_df(),
            "Balance":      _make_good_balance_df(),
            "Cash Flows":   _make_good_cashflow_df(),
        })
        result = load_upload(buf, filename="test.xlsx")
        assert result.has("income")
        assert result.has("balance")
        assert result.has("cashflow")

    def test_flexible_sheet_name_profit_loss(self):
        buf = _make_excel_bytes({
            "Profit & Loss": _make_good_income_df(),
            "Assets":        _make_good_balance_df(),
        })
        result = load_upload(buf, filename="test.xlsx")
        assert result.has("income")
        assert result.has("balance")

    def test_readme_sheet_ignored(self):
        buf = _make_excel_bytes({
            "README":              pd.DataFrame({"A": ["Notes"]}),
            "Income Statement":    _make_good_income_df(),
            "Balance Sheet":       _make_good_balance_df(),
        })
        result = load_upload(buf, filename="test.xlsx")
        assert result.has("income")
        assert result.has("balance")

    def test_source_string_set(self):
        buf = _make_excel_bytes({"Income Statement": _make_good_income_df()})
        result = load_upload(buf, filename="myfile.xlsx")
        assert "myfile.xlsx" in result.source

    def test_available_returns_loaded_keys(self):
        buf = _make_excel_bytes({
            "Income Statement": _make_good_income_df(),
            "Balance Sheet":    _make_good_balance_df(),
        })
        result = load_upload(buf, filename="test.xlsx")
        avail = result.available()
        assert "income" in avail
        assert "balance" in avail
        assert "cashflow" not in avail


# ═══════════════════════════════════════════════════════════════════════════════
# GROUP 4 — Missing Sheets (soft warn behaviour)
# ═══════════════════════════════════════════════════════════════════════════════

class TestMissingSheets:

    def test_missing_cashflow_produces_warning_not_error(self):
        buf = _make_excel_bytes({
            "Income Statement": _make_good_income_df(),
            "Balance Sheet":    _make_good_balance_df(),
        })
        result = load_upload(buf, filename="test.xlsx")
        assert result.data["cashflow"] is None
        assert any("cash" in w.lower() for w in result.warnings)

    def test_only_income_sheet_loaded(self):
        buf = _make_excel_bytes({"Income": _make_good_income_df()})
        result = load_upload(buf, filename="test.xlsx")
        assert result.has("income")
        assert not result.has("balance")
        assert not result.has("cashflow")
        assert len(result.warnings) >= 2  # balance + cashflow missing

    def test_completely_empty_sheet_skipped_with_warning(self):
        buf = _make_excel_bytes({
            "Income Statement": _make_good_income_df(),
            "Balance Sheet":    pd.DataFrame(),       # empty
            "Cash Flows":       _make_good_cashflow_df(),
        })
        result = load_upload(buf, filename="test.xlsx")
        assert result.has("income")
        assert result.has("cashflow")
        assert any("empty" in w.lower() for w in result.warnings)

    def test_nothing_loaded_raises(self):
        buf = _make_excel_bytes({
            "Sheet1": pd.DataFrame({"A": ["no data here"]}),
        })
        with pytest.raises(IngestionError, match="No valid financial statements"):
            load_upload(buf, filename="empty.xlsx")


# ═══════════════════════════════════════════════════════════════════════════════
# GROUP 5 — Bad Data Inside Sheets
# ═══════════════════════════════════════════════════════════════════════════════

class TestBadDataContent:

    def test_all_zero_values_raises(self):
        df = _make_good_income_df().copy()
        for col in ["2020", "2021", "2022", "2023", "2024"]:
            df[col] = 0
        buf = _make_excel_bytes({"Income Statement": df})
        with pytest.raises(IngestionError, match="only zeros"):
            load_upload(buf, filename="zeros.xlsx")

    def test_all_null_values_raises(self):
        df = _make_good_income_df().copy()
        for col in ["2020", "2021", "2022", "2023", "2024"]:
            df[col] = None
        buf = _make_excel_bytes({"Income Statement": df})
        with pytest.raises(IngestionError, match="no numeric values"):
            load_upload(buf, filename="nulls.xlsx")

    def test_no_year_columns_raises(self):
        df = pd.DataFrame({
            "label":   ["Revenue", "Cost", "Profit"],
            "Q1":      [100, 50, 50],
            "Q2":      [110, 55, 55],
        })
        buf = _make_excel_bytes({"Income Statement": df})
        with pytest.raises(IngestionError, match="no detectable year columns"):
            load_upload(buf, filename="noyears.xlsx")

    def test_year_columns_as_integers_detected(self):
        # Some Excel files store 2020 as integer column header
        df = _make_good_income_df().copy()
        df.columns = ["label", 2020, 2021, 2022, 2023, 2024]
        buf = _make_excel_bytes({"Income Statement": df})
        result = load_upload(buf, filename="int_years.xlsx")
        assert result.has("income")
        assert "2020" in result.years


# ═══════════════════════════════════════════════════════════════════════════════
# GROUP 6 — CSV Ingestion
# ═══════════════════════════════════════════════════════════════════════════════

class TestCSVIngestion:

    def test_csv_income_loaded(self):
        df = _make_good_income_df()
        csv_bytes = io.BytesIO(df.to_csv(index=False).encode())
        result = load_upload(csv_bytes, filename="income.csv")
        assert result.has("income") or result.has("balance") or result.has("cashflow")

    def test_csv_empty_raises(self):
        buf = io.BytesIO(b"")
        with pytest.raises(IngestionError):
            load_upload(buf, filename="empty.csv")

    def test_csv_missing_year_columns_raises(self):
        df = pd.DataFrame({
            "label": ["Revenue", "Cost"],
            "Jan":   [100, 50],
            "Feb":   [110, 55],
        })
        buf = io.BytesIO(df.to_csv(index=False).encode())
        with pytest.raises(IngestionError, match="no detectable year columns"):
            load_upload(buf, filename="bad.csv")

    def test_csv_warns_about_missing_statements(self):
        df = _make_good_income_df()
        buf = io.BytesIO(df.to_csv(index=False).encode())
        result = load_upload(buf, filename="partial.csv")
        assert len(result.warnings) > 0


# ═══════════════════════════════════════════════════════════════════════════════
# GROUP 7 — _coerce_numeric Unit Tests
# ═══════════════════════════════════════════════════════════════════════════════

class TestCoerceNumeric:

    def test_plain_integer(self):
        assert _coerce_numeric(1200) == 1200.0

    def test_string_with_commas(self):
        assert _coerce_numeric("1,200,000") == 1200000.0

    def test_parentheses_negative(self):
        assert _coerce_numeric("(500)") == -500.0

    def test_plain_negative(self):
        assert _coerce_numeric("-750") == -750.0

    def test_dash_returns_nan(self):
        assert np.isnan(_coerce_numeric("-"))

    def test_empty_string_returns_nan(self):
        assert np.isnan(_coerce_numeric(""))

    def test_none_returns_nan(self):
        assert np.isnan(_coerce_numeric(None))

    def test_nil_returns_nan(self):
        assert np.isnan(_coerce_numeric("nil"))

    def test_millions_suffix(self):
        assert _coerce_numeric("1.5M") == 1_500_000.0

    def test_thousands_suffix(self):
        assert _coerce_numeric("250K") == 250_000.0

    def test_float_string(self):
        assert _coerce_numeric("3.14") == pytest.approx(3.14)

    def test_already_float(self):
        assert _coerce_numeric(99.9) == 99.9

    def test_na_string_returns_nan(self):
        assert np.isnan(_coerce_numeric("N/A"))


# ═══════════════════════════════════════════════════════════════════════════════
# GROUP 8 — Standardise & Utility Functions
# ═══════════════════════════════════════════════════════════════════════════════

class TestStandardiseDf:

    def test_first_column_renamed_to_label(self):
        df = pd.DataFrame({"Line Item": ["Revenue"], "2020": [5000]})
        result = _standardise_df(df)
        assert "label" in result.columns

    def test_empty_label_rows_dropped(self):
        df = pd.DataFrame({
            "label": ["Revenue", "", None, "Cost"],
            "2020":  [5000, None, None, 2000],
        })
        result = _standardise_df(df)
        assert len(result) == 2
        assert "Revenue" in result["label"].values

    def test_string_numbers_converted(self):
        df = pd.DataFrame({
            "label": ["Revenue"],
            "2020":  ["1,200,000"],
        })
        result = _standardise_df(df)
        assert result.loc[0, "2020"] == 1_200_000.0

    def test_fully_null_column_dropped(self):
        df = pd.DataFrame({
            "label":  ["Revenue", "Cost"],
            "2020":   [5000, 2000],
            "notes":  [None, None],
        })
        result = _standardise_df(df)
        assert "notes" not in result.columns


class TestExtractYears:

    def test_extracts_four_digit_years(self):
        df = pd.DataFrame({
            "label": ["Revenue"],
            "FY2020": [1000], "FY2021": [2000], "2022": [3000],
        })
        df = _standardise_df(df)
        years = _extract_years(df)
        assert set(years) == {"2020", "2021", "2022"}

    def test_non_year_columns_ignored(self):
        df = pd.DataFrame({
            "label": ["Revenue"],
            "Q1":    [100], "Q2": [200],
        })
        result = _extract_years(df)
        assert result == []

    def test_returns_sorted_years(self):
        df = pd.DataFrame({
            "label": ["Revenue"],
            "2023": [1], "2020": [2], "2022": [3], "2021": [4],
        })
        df = _standardise_df(df)
        years = _extract_years(df)
        assert years == sorted(years)


# ═══════════════════════════════════════════════════════════════════════════════
# RUNNER
# ═══════════════════════════════════════════════════════════════════════════════

if __name__ == "__main__":
    import subprocess
    subprocess.run(
        ["pytest", __file__, "-v", "--tb=short"],
        cwd=str(Path(__file__).parent.parent)
    )
