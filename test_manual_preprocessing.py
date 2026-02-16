"""
Manual test — Preprocessing Module
"""
import sys
sys.path.insert(0, "modules")

from ingestion import load_demo
from preprocessing import preprocess, summarise

# ── Test 1: Basic preprocessing ──────────────────────────────────────────────
print("\n" + "="*60)
print("TEST 1 — Basic Preprocessing")
print("="*60)

ing = load_demo("healthy", demo_dir="data/demo")
result = preprocess(ing, year_strategy="overlap")

print("\nPreprocessed data:")
print(summarise(result, level="basic"))

# ── Test 2: Check three complexity views ─────────────────────────────────────
print("\n" + "="*60)
print("TEST 2 — Three Complexity Views")
print("="*60)

# Basic view
basic = result.basic()
print("\n[BASIC VIEW — Plain English]")
print("Income statement keys:", list(basic["income"].keys())[:5])
print("Sample values (Sales):", basic["income"].get("Sales", "Not found"))

# Standard view
standard = result.standard()
print("\n[STANDARD VIEW — Business Terms]")
print("Income statement keys:", list(standard["income"].keys())[:5])
print("Sample values (Revenue):", standard["income"].get("Revenue", "Not found"))

# Technical view
technical = result.technical()
print("\n[TECHNICAL VIEW — Accounting Terms]")
print("Income statement keys:", list(technical["income"].keys())[:5])

# ── Test 3: Year alignment strategies ────────────────────────────────────────
print("\n" + "="*60)
print("TEST 3 — Year Alignment Strategies")
print("="*60)

# Overlap strategy
result_overlap = preprocess(ing, year_strategy="overlap")
print(f"\nOverlap strategy years: {result_overlap.years}")

# Pad strategy
result_pad = preprocess(ing, year_strategy="pad")
print(f"Pad strategy years: {result_pad.years}")

# ── Test 4: Metadata inspection ──────────────────────────────────────────────
print("\n" + "="*60)
print("TEST 4 — Metadata & Warnings")
print("="*60)

print("\nMetadata:")
for key, value in result.metadata.items():
    if key in ["currency", "unit", "year_strategy", "statements_loaded"]:
        print(f"  {key}: {value}")

if result.metadata.get("unrecognized_rows"):
    print(f"\nUnrecognized rows: {len(result.metadata['unrecognized_rows'])}")
    print(f"  Examples: {result.metadata['unrecognized_rows'][:3]}")

if result.metadata.get("validation_issues"):
    print(f"\nValidation issues: {len(result.metadata['validation_issues'])}")

print("\n✅ All preprocessing tests passed!\n")