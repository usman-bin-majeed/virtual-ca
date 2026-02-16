"""
preprocessing.py — Virtual CA Data Preprocessing Module
========================================================
Transforms raw ingestion output into normalized, analysis-ready data.

Philosophy: Progressive Disclosure
- Internal storage uses full canonical schema
- Three view levels: basic (plain English), standard (business terms), technical (accounting)
- User chooses complexity; same data, different presentation

Responsibilities:
  - Map messy row labels to canonical schema keys via fuzzy matching
  - Validate calculated rows against our own calculations
  - Align years across all three statements
  - Normalize units and sign conventions
  - Provide three complexity views of the same data

Raises:
  PreprocessingError — critical failures that prevent analysis
"""

import logging
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple
from difflib import SequenceMatcher

import numpy as np
import pandas as pd

from ingestion import IngestionResult

# ── Logging ───────────────────────────────────────────────────────────────────
logger = logging.getLogger(__name__)


# ── Custom Exception ──────────────────────────────────────────────────────────

class PreprocessingError(Exception):
    """Raised for critical preprocessing failures."""
    pass


# ── Canonical Schema Definition ──────────────────────────────────────────────
# Each item has: labels for 3 complexity levels, aliases for matching, description

SCHEMA = {
    "income": {
        "revenue": {
            "label_basic": "Sales",
            "label_standard": "Revenue",
            "label_technical": "Revenue",
            "aliases": ["revenue", "sales", "turnover", "total revenue", "total sales",
                       "gross revenue", "gross sales", "income", "top line"],
            "description": "Money earned from selling products or services",
            "required": True,
        },
        "cogs": {
            "label_basic": "Costs",
            "label_standard": "Cost of Sales",
            "label_technical": "Cost of Goods Sold (COGS)",
            "aliases": ["cogs", "cost of goods sold", "cost of sales", "cost of revenue",
                       "direct costs", "production costs"],
            "description": "Direct costs to produce what you sold",
            "required": False,  # Not all companies have COGS (e.g., service companies)
        },
        "gross_profit": {
            "label_basic": "Gross Profit",
            "label_standard": "Gross Profit",
            "label_technical": "Gross Profit",
            "aliases": ["gross profit", "gross margin", "gp"],
            "description": "Sales minus direct costs",
            "calculated": True,
            "formula": lambda d: d.get("revenue", 0) - d.get("cogs", 0),
        },
        "operating_expenses": {
            "label_basic": "Expenses",
            "label_standard": "Operating Expenses",
            "label_technical": "Operating Expenses",
            "aliases": ["operating expenses", "opex", "sg&a", "sga", "selling general administrative",
                       "operating costs", "overhead"],
            "description": "Costs to run the business (rent, salaries, marketing)",
            "required": False,
        },
        "depreciation": {
            "label_basic": "Depreciation",
            "label_standard": "Depreciation",
            "label_technical": "Depreciation & Amortization",
            "aliases": ["depreciation", "d&a", "amortization", "depreciation and amortization",
                       "depreciation expense"],
            "description": "Spreading asset costs over time",
            "required": False,
        },
        "ebit": {
            "label_basic": "Operating Profit",
            "label_standard": "Operating Profit (EBIT)",
            "label_technical": "Earnings Before Interest & Tax (EBIT)",
            "aliases": ["ebit", "operating income", "operating profit"],
            "description": "Profit from core operations before interest and tax",
            "calculated": True,
            "formula": lambda d: (d.get("revenue", 0) - d.get("cogs", 0) 
                                 - d.get("operating_expenses", 0) - d.get("depreciation", 0)),
        },
        "interest_expense": {
            "label_basic": "Interest on Loans",
            "label_standard": "Interest Expense",
            "label_technical": "Interest Expense",
            "aliases": ["interest", "interest expense", "interest paid", "finance costs"],
            "description": "Cost of borrowed money",
            "required": False,
        },
        "tax_expense": {
            "label_basic": "Taxes",
            "label_standard": "Tax Expense",
            "label_technical": "Income Tax Expense",
            "aliases": ["tax", "taxes", "tax expense", "income tax", "taxation"],
            "description": "Tax paid on profits",
            "required": False,
        },
        "net_income": {
            "label_basic": "Profit",
            "label_standard": "Net Profit",
            "label_technical": "Net Income",
            "aliases": ["net income", "net profit", "profit", "bottom line", "earnings",
                       "profit after tax", "pat"],
            "description": "What's left after all costs and taxes",
            "required": True,
        },
    },
    
    "balance": {
        "cash": {
            "label_basic": "Cash in Bank",
            "label_standard": "Cash & Equivalents",
            "label_technical": "Cash & Cash Equivalents",
            "aliases": ["cash", "cash and equivalents", "cash & equivalents", "cash and cash equivalents",
                       "bank balance", "liquid assets"],
            "description": "Money immediately available",
            "required": True,
        },
        "accounts_receivable": {
            "label_basic": "Customers Owe You",
            "label_standard": "Receivables",
            "label_technical": "Accounts Receivable",
            "aliases": ["accounts receivable", "receivables", "ar", "trade receivables",
                       "debtors", "trade debtors"],
            "description": "Money customers haven't paid yet",
            "required": False,
        },
        "inventory": {
            "label_basic": "Stock/Inventory",
            "label_standard": "Inventory",
            "label_technical": "Inventory",
            "aliases": ["inventory", "stock", "inventories", "goods"],
            "description": "Products ready to sell",
            "required": False,
        },
        "current_assets": {
            "label_basic": "Short-term Assets",
            "label_standard": "Current Assets",
            "label_technical": "Total Current Assets",
            "aliases": ["current assets", "total current assets", "short term assets"],
            "description": "Assets convertible to cash within a year",
            "calculated": True,
            "formula": lambda d: sum([d.get("cash", 0), d.get("accounts_receivable", 0),
                                     d.get("inventory", 0), d.get("other_current_assets", 0)]),
        },
        "fixed_assets": {
            "label_basic": "Equipment & Property",
            "label_standard": "Fixed Assets",
            "label_technical": "Property, Plant & Equipment (Net)",
            "aliases": ["fixed assets", "ppe", "property plant equipment", "net fixed assets",
                       "tangible assets", "plant and equipment"],
            "description": "Long-term physical assets",
            "required": False,
        },
        "accumulated_depreciation": {
            "label_basic": "Depreciation So Far",
            "label_standard": "Accumulated Depreciation",
            "label_technical": "Accumulated Depreciation",
            "aliases": ["accumulated depreciation", "accum depreciation", "accumulated dep"],
            "description": "Total depreciation charged over time",
            "required": False,
        },
        "share_capital": {
            "label_basic": "Owner's Investment",
            "label_standard": "Share Capital",
            "label_technical": "Share Capital / Common Stock",
            "aliases": ["share capital", "common stock", "capital stock", "issued capital"],
            "description": "Money invested by owners",
            "required": False,
        },
        "retained_earnings": {
            "label_basic": "Accumulated Profits",
            "label_standard": "Retained Earnings",
            "label_technical": "Retained Earnings",
            "aliases": ["retained earnings", "accumulated earnings", "reserves"],
            "description": "Profits kept in the business",
            "required": False,
        },
        "total_assets": {
            "label_basic": "Everything You Own",
            "label_standard": "Total Assets",
            "label_technical": "Total Assets",
            "aliases": ["total assets", "assets"],
            "description": "Sum of all assets",
            "required": True,
        },
        "accounts_payable": {
            "label_basic": "You Owe Others",
            "label_standard": "Payables",
            "label_technical": "Accounts Payable",
            "aliases": ["accounts payable", "payables", "ap", "trade payables",
                       "creditors", "trade creditors"],
            "description": "Bills you haven't paid yet",
            "required": False,
        },
        "short_term_debt": {
            "label_basic": "Short-term Loans",
            "label_standard": "Short-term Debt",
            "label_technical": "Short-term Debt & Current Portion of LT Debt",
            "aliases": ["short term debt", "short-term debt", "current debt", "std",
                       "current portion", "current portion of long term debt"],
            "description": "Loans due within a year",
            "required": False,
        },
        "current_liabilities": {
            "label_basic": "Bills Due Soon",
            "label_standard": "Current Liabilities",
            "label_technical": "Total Current Liabilities",
            "aliases": ["current liabilities", "total current liabilities", "short term liabilities"],
            "description": "Debts due within a year",
            "calculated": True,
            "formula": lambda d: sum([d.get("accounts_payable", 0), d.get("short_term_debt", 0),
                                     d.get("other_current_liabilities", 0)]),
        },
        "long_term_debt": {
            "label_basic": "Long-term Loans",
            "label_standard": "Long-term Debt",
            "label_technical": "Long-term Debt",
            "aliases": ["long term debt", "long-term debt", "ltd", "non current debt",
                       "term loans"],
            "description": "Loans due after a year",
            "required": False,
        },
        "total_equity": {
            "label_basic": "Owner's Investment",
            "label_standard": "Equity",
            "label_technical": "Total Shareholders' Equity",
            "aliases": ["equity", "shareholders equity", "total equity", "shareholder equity",
                       "stockholders equity", "net worth", "book value"],
            "description": "Owner's stake in the business",
            "required": True,
        },
    },
    
    "cashflow": {
        "net_income_cf": {
            "label_basic": "Profit (from income statement)",
            "label_standard": "Net Income",
            "label_technical": "Net Income",
            "aliases": ["net income", "net profit", "profit", "earnings"],
            "description": "Starting point for cash flow",
            "required": False,
        },
        "depreciation_add": {
            "label_basic": "Depreciation (add back)",
            "label_standard": "Depreciation",
            "label_technical": "Depreciation & Amortization",
            "aliases": ["depreciation", "d&a", "depreciation add", "depreciation addback"],
            "description": "Non-cash expense added back",
            "required": False,
        },
        "cfo": {
            "label_basic": "Cash from Business",
            "label_standard": "Operating Cash Flow",
            "label_technical": "Cash from Operating Activities (CFO)",
            "aliases": ["cfo", "operating cash flow", "cash from operations", "operating activities",
                       "cash from operating activities"],
            "description": "Cash generated from day-to-day business",
            "required": True,
        },
        "capex": {
            "label_basic": "Cash Spent on Growth",
            "label_standard": "Capital Expenditure",
            "label_technical": "Capital Expenditure (CapEx)",
            "aliases": ["capex", "capital expenditure", "capital expenditures", "investing activities",
                       "purchase of ppe", "purchase of fixed assets"],
            "description": "Cash spent buying equipment/property",
            "required": False,
        },
        "cfi": {
            "label_basic": "Cash from Investments",
            "label_standard": "Investing Cash Flow",
            "label_technical": "Cash from Investing Activities (CFI)",
            "aliases": ["cfi", "investing cash flow", "cash from investing"],
            "description": "Cash from buying/selling assets",
            "calculated": True,
            "formula": lambda d: d.get("capex", 0),  # simplified — capex is main component
        },
        "dividends": {
            "label_basic": "Cash Paid to Owners",
            "label_standard": "Dividends Paid",
            "label_technical": "Dividends Paid",
            "aliases": ["dividends", "dividend", "dividends paid", "dividend payment"],
            "description": "Profits distributed to owners",
            "required": False,
        },
        "free_cash_flow": {
            "label_basic": "Free Cash",
            "label_standard": "Free Cash Flow",
            "label_technical": "Free Cash Flow (FCF)",
            "aliases": ["free cash flow", "fcf", "unlevered free cash flow"],
            "description": "Cash available after investments",
            "calculated": True,
            "formula": lambda d: d.get("cfo", 0) + d.get("capex", 0),
        },
        "net_cash_change": {
            "label_basic": "Net Change in Cash",
            "label_standard": "Net Change in Cash",
            "label_technical": "Net Increase (Decrease) in Cash",
            "aliases": ["net change in cash", "change in cash", "net increase in cash"],
            "description": "Overall change in cash balance",
            "calculated": True,
            "formula": lambda d: d.get("cfo", 0) + d.get("cfi", 0) + d.get("cff", 0),
        },
    },
}


# ── Result Container ──────────────────────────────────────────────────────────

@dataclass
class PreprocessedData:
    """
    Holds normalized financial data with three complexity views.
    
    Attributes
    ----------
    data : dict
        Full canonical data: {"income": {...}, "balance": {...}, "cashflow": {...}}
    years : list[str]
        Year columns present in the data
    metadata : dict
        Processing info: currency, units, warnings, unrecognized rows, etc.
    """
    data: Dict = field(default_factory=dict)
    years: List[str] = field(default_factory=list)
    metadata: Dict = field(default_factory=dict)
    
    def basic(self) -> Dict:
        """
        Plain English view — no jargon.
        Returns data with simple labels like "Sales", "Profit", "Cash in Bank".
        """
        return self._transform_view("label_basic")
    
    def standard(self) -> Dict:
        """
        Business terms view — common language.
        Returns data with standard labels like "Revenue", "Net Profit", "Cash & Equivalents".
        """
        return self._transform_view("label_standard")
    
    def technical(self) -> Dict:
        """
        Full accounting view — proper terms.
        Returns data with technical labels like "COGS", "EBIT", "Total Shareholders' Equity".
        """
        return self._transform_view("label_technical")
    
    def get(self, level: str = "basic") -> Dict:
        """
        Get data at specified complexity level.
        
        Parameters
        ----------
        level : {"basic", "standard", "technical"}
        
        Returns
        -------
        dict : Financial data with appropriate labels for the complexity level
        """
        if level == "basic":
            return self.basic()
        elif level == "standard":
            return self.standard()
        else:
            return self.technical()
    
    def _transform_view(self, label_key: str) -> Dict:
        """Transform internal data to specified label complexity."""
        result = {}
        for stmt_type in ["income", "balance", "cashflow"]:
            if stmt_type not in self.data:
                continue
            result[stmt_type] = {}
            for key, values in self.data[stmt_type].items():
                schema_item = SCHEMA.get(stmt_type, {}).get(key, {})
                friendly_label = schema_item.get(label_key, key)
                result[stmt_type][friendly_label] = values
        return result


# ── Public API ────────────────────────────────────────────────────────────────

def preprocess(
    ingestion_result: IngestionResult,
    year_strategy: str = "overlap",
    validation_tolerance: float = 0.05,
) -> PreprocessedData:
    """
    Convert raw ingestion output into normalized, analysis-ready data.
    
    Parameters
    ----------
    ingestion_result : IngestionResult
        Output from ingestion.load_demo() or ingestion.load_upload()
    year_strategy : {"overlap", "pad"}
        - "overlap": Use only years present in all statements
        - "pad": Use all years, fill missing with NaN
    validation_tolerance : float
        Percentage tolerance when validating calculated rows (default: 5%)
    
    Returns
    -------
    PreprocessedData
        Normalized data with canonical keys, aligned years, and metadata
    
    Raises
    ------
    PreprocessingError
        Critical failures (e.g., cannot identify revenue in income statement)
    """
    logger.info("Starting preprocessing with year_strategy=%s", year_strategy)
    
    # ── Step 1: Extract and align years ──────────────────────────────────────
    all_years, aligned_years = _align_years(ingestion_result, year_strategy)
    
    # ── Step 2: Map each statement to canonical schema ───────────────────────
    canonical_data = {}
    unrecognized = []
    validation_issues = []
    
    for stmt_type in ["income", "balance", "cashflow"]:
        raw_df = ingestion_result.data.get(stmt_type)
        if raw_df is None:
            logger.info("Statement '%s' not present — skipping", stmt_type)
            continue
        
        mapped, unrec, issues = _map_to_schema(
            raw_df, stmt_type, aligned_years, validation_tolerance
        )
        canonical_data[stmt_type] = mapped
        unrecognized.extend(unrec)
        validation_issues.extend(issues)
    
    # ── Step 3: Validate required fields ─────────────────────────────────────
    _validate_required_fields(canonical_data)
    
    # ── Step 4: Calculate derived fields ─────────────────────────────────────
    _calculate_derived_fields(canonical_data)
    
    # ── Step 5: Build metadata ───────────────────────────────────────────────
    metadata = {
        "currency": "USD",  # TODO: detect from file if possible
        "unit": "thousands",  # TODO: detect from file
        "year_strategy": year_strategy,
        "years_available": all_years,
        "years_aligned": aligned_years,
        "unrecognized_rows": unrecognized,
        "validation_issues": validation_issues,
        "statements_loaded": list(canonical_data.keys()),
    }
    
    logger.info("Preprocessing complete: %d statements, %d years",
                len(canonical_data), len(aligned_years))
    
    return PreprocessedData(
        data=canonical_data,
        years=aligned_years,
        metadata=metadata,
    )


# ── Year Alignment ────────────────────────────────────────────────────────────

def _align_years(
    ingestion_result: IngestionResult,
    strategy: str
) -> Tuple[Dict[str, List[str]], List[str]]:
    """
    Determine which years to use based on alignment strategy.
    
    Returns
    -------
    all_years : dict
        Years available per statement: {"income": [...], "balance": [...], ...}
    aligned_years : list
        Final year list to use for analysis
    """
    all_years = {}
    
    for stmt_type in ["income", "balance", "cashflow"]:
        df = ingestion_result.data.get(stmt_type)
        if df is not None:
            # Year columns are everything except 'label'
            year_cols = [c for c in df.columns if c != "label"]
            all_years[stmt_type] = year_cols
    
    if not all_years:
        raise PreprocessingError(
            "No financial statements available for preprocessing."
        )
    
    if strategy == "overlap":
        # Intersection of all year sets
        year_sets = [set(years) for years in all_years.values()]
        common = sorted(set.intersection(*year_sets))
        if not common:
            raise PreprocessingError(
                "No overlapping years found across statements. "
                f"Available years: {all_years}"
            )
        aligned = common
        logger.info("Using overlapping years: %s", aligned)
    
    elif strategy == "pad":
        # Union of all year sets
        year_sets = [set(years) for years in all_years.values()]
        union = sorted(set.union(*year_sets))
        aligned = union
        logger.info("Using all years (padded): %s", aligned)
    
    else:
        raise PreprocessingError(f"Unknown year_strategy: '{strategy}'")
    
    return all_years, aligned


# ── Schema Mapping ────────────────────────────────────────────────────────────

def _map_to_schema(
    df: pd.DataFrame,
    stmt_type: str,
    aligned_years: List[str],
    tolerance: float
) -> Tuple[Dict, List[str], List[str]]:
    """
    Map dataframe rows to canonical schema keys.
    
    Returns
    -------
    mapped : dict
        Canonical data: {key: [year1_val, year2_val, ...]}
    unrecognized : list[str]
        Row labels that couldn't be matched
    validation_issues : list[str]
        Calculated row validation failures
    """
    schema = SCHEMA.get(stmt_type, {})
    mapped = {}
    unrecognized = []
    validation_issues = []
    
    # Build reverse lookup: alias → canonical key
    alias_map = {}
    for key, item in schema.items():
        for alias in item.get("aliases", []):
            alias_map[alias.lower().strip()] = key
    
    # Process each row
    for idx, row in df.iterrows():
        label = str(row["label"]).strip()
        label_lower = label.lower()
        
        # Try exact match first
        canonical_key = alias_map.get(label_lower)
        
        # If no exact match, try fuzzy
        if canonical_key is None:
            canonical_key, confidence = _fuzzy_match(label_lower, alias_map)
            if confidence < 0.6:  # threshold
                unrecognized.append(label)
                logger.warning("Could not match row '%s' (confidence %.2f)", label, confidence)
                continue
        
        # Extract values for aligned years
        values = []
        for year in aligned_years:
            if year in df.columns:
                val = row[year]
                # Handle NaN and ensure float
                values.append(float(val) if pd.notna(val) else np.nan)
            else:
                # Year not in this statement — pad with NaN
                values.append(np.nan)
        
        mapped[canonical_key] = values
        logger.debug("Mapped '%s' → %s (values: %s)", label, canonical_key, values)
    
    # Validate calculated fields if present
    for key, item in schema.items():
        if item.get("calculated") and key in mapped:
            formula = item.get("formula")
            if formula:
                user_values = mapped[key]
                calc_values = _apply_formula(formula, mapped, len(aligned_years))
                
                for i, (user_val, calc_val) in enumerate(zip(user_values, calc_values)):
                    if pd.notna(user_val) and pd.notna(calc_val):
                        if calc_val != 0:
                            pct_diff = abs(user_val - calc_val) / abs(calc_val)
                            if pct_diff > tolerance:
                                msg = (f"{key} for year {aligned_years[i]}: "
                                      f"user={user_val:.0f}, calculated={calc_val:.0f} "
                                      f"(diff={pct_diff*100:.1f}%)")
                                validation_issues.append(msg)
                                logger.warning("Validation issue: %s", msg)
                                # Use calculated value
                                mapped[key][i] = calc_val
    
    return mapped, unrecognized, validation_issues


def _fuzzy_match(label: str, alias_map: Dict[str, str]) -> Tuple[Optional[str], float]:
    """
    Find best fuzzy match for a label among known aliases.
    
    Returns
    -------
    canonical_key : str or None
    confidence : float (0.0 to 1.0)
    """
    label_lower = label.lower().strip()
    best_match = None
    best_score = 0.0
    
    for alias, key in alias_map.items():
        score = SequenceMatcher(None, label_lower, alias).ratio()
        if score > best_score:
            best_score = score
            best_match = key
    
    return best_match, best_score


def _apply_formula(formula, data: Dict, n_years: int) -> List[float]:
    """
    Apply a formula function to compute derived values.
    Formula receives a dict-like object with .get(key, default) support.
    """
    results = []
    for i in range(n_years):
        # Build a dict with single-year values for this index
        year_data = {k: (v[i] if i < len(v) else np.nan) for k, v in data.items()}
        
        # Make it support .get() with default
        class YearData(dict):
            def get(self, key, default=0):
                val = super().get(key, default)
                return default if pd.isna(val) else val
        
        try:
            result = formula(YearData(year_data))
            results.append(result)
        except Exception as e:
            logger.error("Formula failed for index %d: %s", i, e)
            results.append(np.nan)
    
    return results


# ── Validation ────────────────────────────────────────────────────────────────

def _validate_required_fields(canonical_data: Dict):
    """
    Ensure all required fields are present.
    Raises PreprocessingError if critical fields are missing.
    """
    for stmt_type, schema in SCHEMA.items():
        if stmt_type not in canonical_data:
            continue
        
        for key, item in schema.items():
            if item.get("required") and key not in canonical_data[stmt_type]:
                raise PreprocessingError(
                    f"Required field '{key}' not found in {stmt_type} statement. "
                    f"Expected one of: {item.get('aliases')}"
                )


# ── Derived Field Calculation ────────────────────────────────────────────────

def _calculate_derived_fields(canonical_data: Dict):
    """
    Compute all calculated fields that weren't already in the user's file.
    """
    for stmt_type, schema in SCHEMA.items():
        if stmt_type not in canonical_data:
            continue
        
        data = canonical_data[stmt_type]
        n_years = len(next(iter(data.values()))) if data else 0
        
        for key, item in schema.items():
            if item.get("calculated") and key not in data:
                formula = item.get("formula")
                if formula:
                    values = _apply_formula(formula, data, n_years)
                    data[key] = values
                    logger.debug("Calculated field '%s' → %s", key, values)


# ── Utility ───────────────────────────────────────────────────────────────────

def summarise(result: PreprocessedData, level: str = "basic") -> str:
    """
    Return a human-readable summary of preprocessing results.
    
    Parameters
    ----------
    result : PreprocessedData
    level : {"basic", "standard", "technical"}
    
    Returns
    -------
    str : Formatted summary
    """
    lines = [
        f"Complexity Level : {level.upper()}",
        f"Statements       : {', '.join(result.metadata['statements_loaded'])}",
        f"Years            : {', '.join(result.years)}",
        f"Year Strategy    : {result.metadata['year_strategy']}",
    ]
    
    if result.metadata.get("unrecognized_rows"):
        lines.append(f"Unrecognized     : {len(result.metadata['unrecognized_rows'])} rows")
    
    if result.metadata.get("validation_issues"):
        lines.append(f"Validations      : {len(result.metadata['validation_issues'])} issues")
    
    # Show sample data from the chosen view
    view_data = result.get(level)
    if "income" in view_data:
        first_key = list(view_data["income"].keys())[0]
        first_val = view_data["income"][first_key][0] if view_data["income"][first_key] else "N/A"
        lines.append(f"Sample ({first_key}): {first_val}")
    
    return "\n".join(lines)
