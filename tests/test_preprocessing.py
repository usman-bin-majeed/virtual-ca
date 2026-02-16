"""
test_preprocessing.py — Test Suite for preprocessing.py
========================================================
Tests fuzzy matching, year alignment, validation, and view transformations.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "modules"))

import numpy as np
import pandas as pd
from preprocessing import (
    preprocess, PreprocessingError, PreprocessedData,
    _fuzzy_match, _align_years, SCHEMA
)
from ingestion import IngestionResult


# ── Test Helpers ─────────────────────────────────────────────────────────────

def make_ingestion_result(income_df=None, balance_df=None, cashflow_df=None):
    """Helper to create IngestionResult objects for testing."""
    data = {}
    all_years = set()
    
    if income_df is not None:
        data["income"] = income_df
        all_years.update([c for c in income_df.columns if c != "label"])
    if balance_df is not None:
        data["balance"] = balance_df
        all_years.update([c for c in balance_df.columns if c != "label"])
    if cashflow_df is not None:
        data["cashflow"] = cashflow_df
        all_years.update([c for c in cashflow_df.columns if c != "label"])
    
    return IngestionResult(
        data=data,
        years=sorted(all_years),
        source="Test",
        warnings=[],
    )


def make_simple_income_df():
    """Standard income statement for testing."""
    return pd.DataFrame({
        "label": ["Revenue", "Cost of Goods Sold", "Operating Expenses",
                 "Depreciation", "Interest Expense", "Tax Expense", "Net Income"],
        "2020": [5200, 2860, 780, 150, 80, 300, 832],
        "2021": [5980, 3230, 860, 160, 75, 365, 996],
        "2022": [6850, 3630, 960, 175, 70, 435, 1206],
    })


def make_simple_balance_df():
    """Standard balance sheet for testing."""
    return pd.DataFrame({
        "label": ["Cash & Equivalents", "Accounts Receivable", "Inventory",
                 "Total Assets", "Accounts Payable", "Short-term Debt",
                 "Long-term Debt", "Total Equity"],
        "2020": [620, 480, 390, 2090, 310, 250, 800, 1590],
        "2021": [720, 540, 440, 2400, 345, 230, 720, 1895],
        "2022": [870, 610, 490, 2755, 385, 210, 640, 2290],
    })


def make_simple_cashflow_df():
    """Standard cash flow statement for testing."""
    return pd.DataFrame({
        "label": ["Net Income", "Depreciation", "Cash from Operations", "Capex"],
        "2020": [832, 150, 917, -250],
        "2021": [996, 160, 1081, -260],
        "2022": [1206, 175, 1276, -280],
    })


# ── Minimal Test Runner (no pytest) ──────────────────────────────────────────

results = {"pass": 0, "fail": 0, "errors": []}

def assert_(cond, msg="assertion failed"):
    if not cond:
        raise AssertionError(msg)

def run(name, fn):
    try:
        fn()
        print(f"  ✅  {name}")
        results["pass"] += 1
    except Exception as e:
        print(f"  ❌  {name}  →  {e}")
        results["fail"] += 1
        import traceback
        results["errors"].append((name, traceback.format_exc()))

def expect_raises(exc_class, match, fn):
    try:
        fn()
        raise AssertionError(f"Expected {exc_class.__name__} not raised")
    except exc_class as e:
        if match and match.lower() not in str(e).lower():
            raise AssertionError(f"Got '{e}' — expected '{match}'")


# ══════════════════════════════════════════════════════════════════════════════
# GROUP 1 — Fuzzy Matching
# ══════════════════════════════════════════════════════════════════════════════

print("\n" + "="*60)
print("GROUP 1 — Fuzzy Matching")
print("="*60)

def test_exact_match():
    alias_map = {"revenue": "revenue", "sales": "revenue"}
    key, conf = _fuzzy_match("revenue", alias_map)
    assert_(key == "revenue" and conf == 1.0, f"got {key}, {conf}")

def test_close_match():
    alias_map = {"accounts receivable": "accounts_receivable"}
    key, conf = _fuzzy_match("account receivable", alias_map)
    assert_(key == "accounts_receivable" and conf > 0.8, f"conf={conf}")

def test_no_match():
    alias_map = {"revenue": "revenue"}
    key, conf = _fuzzy_match("xyz", alias_map)
    assert_(conf < 0.6, f"unexpected high conf={conf}")

def test_case_insensitive():
    alias_map = {"revenue": "revenue"}
    key, conf = _fuzzy_match("REVENUE", alias_map)
    assert_(key == "revenue" and conf == 1.0)

run("exact_alias_match", test_exact_match)
run("close_fuzzy_match", test_close_match)
run("no_match_low_conf", test_no_match)
run("case_insensitive", test_case_insensitive)


# ══════════════════════════════════════════════════════════════════════════════
# GROUP 2 — Year Alignment
# ══════════════════════════════════════════════════════════════════════════════

print("\n" + "="*60)
print("GROUP 2 — Year Alignment")
print("="*60)

def test_overlap_strategy():
    ing = make_ingestion_result(
        income_df=pd.DataFrame({"label": ["Revenue"], "2020": [100], "2021": [110], "2022": [120]}),
        balance_df=pd.DataFrame({"label": ["Cash"], "2021": [50], "2022": [60], "2023": [70]}),
    )
    all_yrs, aligned = _align_years(ing, "overlap")
    assert_(aligned == ["2021", "2022"], f"got {aligned}")

def test_pad_strategy():
    ing = make_ingestion_result(
        income_df=pd.DataFrame({"label": ["Revenue"], "2020": [100], "2021": [110]}),
        balance_df=pd.DataFrame({"label": ["Cash"], "2021": [50], "2022": [60]}),
    )
    all_yrs, aligned = _align_years(ing, "pad")
    assert_(set(aligned) == {"2020", "2021", "2022"}, f"got {aligned}")

def test_overlap_empty_raises():
    ing = make_ingestion_result(
        income_df=pd.DataFrame({"label": ["Revenue"], "2020": [100]}),
        balance_df=pd.DataFrame({"label": ["Cash"], "2021": [50]}),
    )
    def run_it():
        _align_years(ing, "overlap")
    expect_raises(PreprocessingError, "No overlapping years", run_it)

run("overlap_strategy", test_overlap_strategy)
run("pad_strategy", test_pad_strategy)
run("overlap_empty_raises", test_overlap_empty_raises)


# ══════════════════════════════════════════════════════════════════════════════
# GROUP 3 — Basic Preprocessing (Happy Path)
# ══════════════════════════════════════════════════════════════════════════════

print("\n" + "="*60)
print("GROUP 3 — Basic Preprocessing (Happy Path)")
print("="*60)

def test_simple_income_processing():
    ing = make_ingestion_result(income_df=make_simple_income_df())
    result = preprocess(ing)
    assert_("income" in result.data)
    assert_("revenue" in result.data["income"])
    assert_(len(result.years) == 3)

def test_all_three_statements():
    ing = make_ingestion_result(
        income_df=make_simple_income_df(),
        balance_df=make_simple_balance_df(),
        cashflow_df=make_simple_cashflow_df(),
    )
    result = preprocess(ing)
    assert_(len(result.data) == 3)
    assert_("income" in result.data and "balance" in result.data and "cashflow" in result.data)

def test_years_extracted():
    ing = make_ingestion_result(income_df=make_simple_income_df())
    result = preprocess(ing)
    assert_(result.years == ["2020", "2021", "2022"])

def test_metadata_present():
    ing = make_ingestion_result(income_df=make_simple_income_df())
    result = preprocess(ing)
    assert_("currency" in result.metadata)
    assert_("unit" in result.metadata)
    assert_(result.metadata["year_strategy"] == "overlap")

run("simple_income", test_simple_income_processing)
run("all_3_statements", test_all_three_statements)
run("years_extracted", test_years_extracted)
run("metadata_present", test_metadata_present)


# ══════════════════════════════════════════════════════════════════════════════
# GROUP 4 — View Transformations (Basic/Standard/Technical)
# ══════════════════════════════════════════════════════════════════════════════

print("\n" + "="*60)
print("GROUP 4 — View Transformations")
print("="*60)

def test_basic_view():
    ing = make_ingestion_result(income_df=make_simple_income_df())
    result = preprocess(ing)
    basic = result.basic()
    assert_("income" in basic)
    # Check that labels are simple (from label_basic in schema)
    assert_("Sales" in basic["income"], f"keys: {list(basic['income'].keys())}")

def test_standard_view():
    ing = make_ingestion_result(income_df=make_simple_income_df())
    result = preprocess(ing)
    standard = result.standard()
    assert_("income" in standard)
    assert_("Revenue" in standard["income"], f"keys: {list(standard['income'].keys())}")

def test_technical_view():
    ing = make_ingestion_result(income_df=make_simple_income_df())
    result = preprocess(ing)
    tech = result.technical()
    assert_("income" in tech)
    # Technical view uses same label as standard for most items
    assert_("Revenue" in tech["income"] or "revenue" in tech["income"])

def test_get_method():
    ing = make_ingestion_result(income_df=make_simple_income_df())
    result = preprocess(ing)
    assert_(result.get("basic") == result.basic())
    assert_(result.get("standard") == result.standard())
    assert_(result.get("technical") == result.technical())

run("basic_view_labels", test_basic_view)
run("standard_view_labels", test_standard_view)
run("technical_view_labels", test_technical_view)
run("get_method_works", test_get_method)


# ══════════════════════════════════════════════════════════════════════════════
# GROUP 5 — Calculated Fields & Validation
# ══════════════════════════════════════════════════════════════════════════════

print("\n" + "="*60)
print("GROUP 5 — Calculated Fields & Validation")
print("="*60)

def test_gross_profit_calculated():
    # File without gross profit — should be calculated
    df = pd.DataFrame({
        "label": ["Revenue", "Cost of Goods Sold", "Net Income"],
        "2020": [5200, 2860, 832],
        "2021": [5980, 3230, 996],
    })
    ing = make_ingestion_result(income_df=df)
    result = preprocess(ing)
    assert_("gross_profit" in result.data["income"])
    gp = result.data["income"]["gross_profit"]
    assert_(gp[0] == 5200 - 2860, f"gp={gp}")

def test_gross_profit_validated():
    # File with gross profit — should validate against calculation
    df = pd.DataFrame({
        "label": ["Revenue", "Cost of Goods Sold", "Gross Profit", "Net Income"],
        "2020": [5200, 2860, 2340, 832],  # 2340 is correct
        "2021": [5980, 3230, 2750, 996],  # 2750 is correct
    })
    ing = make_ingestion_result(income_df=df)
    result = preprocess(ing, validation_tolerance=0.05)
    # Should pass validation
    assert_(len(result.metadata["validation_issues"]) == 0, f"issues: {result.metadata['validation_issues']}")

def test_gross_profit_validation_failure():
    # File with WRONG gross profit
    df = pd.DataFrame({
        "label": ["Revenue", "Cost of Goods Sold", "Gross Profit", "Net Income"],
        "2020": [5200, 2860, 9999, 832],  # 9999 is way off
    })
    ing = make_ingestion_result(income_df=df)
    result = preprocess(ing, validation_tolerance=0.05)
    # Should flag validation issue and replace with calculated value
    assert_(len(result.metadata["validation_issues"]) > 0)
    gp = result.data["income"]["gross_profit"][0]
    assert_(abs(gp - (5200 - 2860)) < 1, f"gp={gp}")  # should be corrected

run("gp_calculated_when_missing", test_gross_profit_calculated)
run("gp_validated_when_present", test_gross_profit_validated)
run("gp_validation_failure_corrects", test_gross_profit_validation_failure)


# ══════════════════════════════════════════════════════════════════════════════
# GROUP 6 — Unrecognized Rows
# ══════════════════════════════════════════════════════════════════════════════

print("\n" + "="*60)
print("GROUP 6 — Unrecognized Rows")
print("="*60)

def test_unrecognized_row_logged():
    df = pd.DataFrame({
        "label": ["Revenue", "Mystery Item XYZ", "Net Income"],
        "2020": [5200, 100, 832],
    })
    ing = make_ingestion_result(income_df=df)
    result = preprocess(ing)
    unrec = result.metadata["unrecognized_rows"]
    assert_(len(unrec) > 0, f"expected unrecognized rows, got {unrec}")
    assert_("Mystery Item XYZ" in unrec)

def test_processing_continues_with_unrecognized():
    df = pd.DataFrame({
        "label": ["Revenue", "Unknown Thing", "Net Income"],
        "2020": [5200, 100, 832],
    })
    ing = make_ingestion_result(income_df=df)
    result = preprocess(ing)
    # Should still have revenue and net_income
    assert_("revenue" in result.data["income"])
    assert_("net_income" in result.data["income"])

run("unrecognized_logged", test_unrecognized_row_logged)
run("processing_continues", test_processing_continues_with_unrecognized)


# ══════════════════════════════════════════════════════════════════════════════
# GROUP 7 — Missing Required Fields
# ══════════════════════════════════════════════════════════════════════════════

print("\n" + "="*60)
print("GROUP 7 — Missing Required Fields")
print("="*60)

def test_missing_revenue_raises():
    # Income statement without revenue
    df = pd.DataFrame({
        "label": ["Operating Expenses", "Net Income"],
        "2020": [780, 832],
    })
    ing = make_ingestion_result(income_df=df)
    def run_it():
        preprocess(ing)
    expect_raises(PreprocessingError, "Required field 'revenue'", run_it)

def test_missing_net_income_raises():
    df = pd.DataFrame({
        "label": ["Revenue", "Cost of Goods Sold"],
        "2020": [5200, 2860],
    })
    ing = make_ingestion_result(income_df=df)
    def run_it():
        preprocess(ing)
    expect_raises(PreprocessingError, "Required field 'net_income'", run_it)

run("missing_revenue_raises", test_missing_revenue_raises)
run("missing_net_income_raises", test_missing_net_income_raises)


# ══════════════════════════════════════════════════════════════════════════════
# GROUP 8 — Year Padding (NaN handling)
# ══════════════════════════════════════════════════════════════════════════════

print("\n" + "="*60)
print("GROUP 8 — Year Padding")
print("="*60)

def test_pad_strategy_fills_nan():
    ing = make_ingestion_result(
        income_df=pd.DataFrame({"label": ["Revenue", "Net Income"], "2020": [100, 10], "2021": [110, 12]}),
        balance_df=pd.DataFrame({"label": ["Cash", "Total Assets", "Total Equity"], "2022": [50, 100, 80]}),
    )
    result = preprocess(ing, year_strategy="pad")
    # Revenue should have NaN for 2022
    rev = result.data["income"]["revenue"]
    assert_(len(rev) == 3)  # 2020, 2021, 2022
    assert_(np.isnan(rev[2]), f"expected NaN at index 2, got {rev[2]}")

def test_pad_metadata_shows_all_years():
    ing = make_ingestion_result(
        income_df=pd.DataFrame({"label": ["Revenue", "Net Income"], "2020": [100, 10]}),
        balance_df=pd.DataFrame({"label": ["Cash", "Total Assets", "Total Equity"], "2021": [50, 100, 80]}),
    )
    result = preprocess(ing, year_strategy="pad")
    assert_(set(result.years) == {"2020", "2021"})

run("pad_fills_nan", test_pad_strategy_fills_nan)
run("pad_metadata_years", test_pad_metadata_shows_all_years)


# ══════════════════════════════════════════════════════════════════════════════
# GROUP 9 — Real Demo File Integration
# ══════════════════════════════════════════════════════════════════════════════

print("\n" + "="*60)
print("GROUP 9 — Demo File Integration")
print("="*60)

def test_healthy_demo():
    from ingestion import load_demo
    demo_dir = Path(__file__).parent.parent / "data" / "demo"
    ing = load_demo("healthy", demo_dir=demo_dir)
    result = preprocess(ing)
    assert_("income" in result.data)
    assert_("balance" in result.data)
    assert_("cashflow" in result.data)
    assert_(len(result.years) == 5)

def test_distressed_demo():
    from ingestion import load_demo
    demo_dir = Path(__file__).parent.parent / "data" / "demo"
    ing = load_demo("distressed", demo_dir=demo_dir)
    result = preprocess(ing)
    assert_("net_income" in result.data["income"])
    assert_("revenue" in result.data["income"])
    # Verify structure — 5 years of data
    assert_(len(result.data["income"]["revenue"]) == 5)
    # Distressed company should show declining revenue
    rev = result.data["income"]["revenue"]
    valid_rev = [v for v in rev if not np.isnan(v)]
    assert_(len(valid_rev) > 0, "should have some revenue data")
    # First year > last year (declining)
    if len(valid_rev) >= 2:
        assert_(valid_rev[0] > valid_rev[-1], f"expected declining revenue: {valid_rev}")

def test_recovering_demo():
    from ingestion import load_demo
    demo_dir = Path(__file__).parent.parent / "data" / "demo"
    ing = load_demo("recovering", demo_dir=demo_dir)
    result = preprocess(ing)
    assert_("revenue" in result.data["income"])

run("healthy_demo_file", test_healthy_demo)
run("distressed_demo_file", test_distressed_demo)
run("recovering_demo_file", test_recovering_demo)


# ══════════════════════════════════════════════════════════════════════════════
# Summary
# ══════════════════════════════════════════════════════════════════════════════

total = results["pass"] + results["fail"]
print(f"\n{'='*60}")
print(f"  {results['pass']}/{total} passed  |  {results['fail']} failed")
print(f"{'='*60}")

if results["errors"]:
    print("\n── Failed Tests ──")
    for name, tb in results["errors"]:
        print(f"\n{name}:")
        print(tb)
