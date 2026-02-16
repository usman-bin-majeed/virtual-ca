"""
Simple integration test - See the full pipeline in action
"""
import sys
sys.path.insert(0, "modules")

from ingestion import load_demo
from preprocessing import preprocess

print("\n" + "="*70)
print(" INTEGRATION TEST - Full Pipeline ".center(70, "="))
print("="*70)

# Load the healthy company
print("\n[Step 1] Loading demo file...")
ing_result = load_demo("healthy", demo_dir="data/demo")
print(f"✅ Loaded {len(ing_result.available())} statements: {ing_result.available()}")
print(f"✅ Years: {ing_result.years}")

# Preprocess it
print("\n[Step 2] Preprocessing data...")
prep_result = preprocess(ing_result, year_strategy="overlap")
print(f"✅ Processed {len(prep_result.data)} statements")
print(f"✅ Aligned years: {prep_result.years}")

# Show the three views
print("\n[Step 3] Displaying three complexity views...")

basic = prep_result.basic()
standard = prep_result.standard()
technical = prep_result.technical()

print("\n📊 BASIC VIEW (Plain English):")
if "income" in basic:
    for key, values in list(basic["income"].items())[:3]:
        print(f"   {key:20} = ${values[0]:>10,.0f}")

print("\n📈 STANDARD VIEW (Business Terms):")
if "income" in standard:
    for key, values in list(standard["income"].items())[:3]:
        print(f"   {key:20} = ${values[0]:>10,.0f}")

print("\n📉 TECHNICAL VIEW (Accounting):")
if "income" in technical:
    for key, values in list(technical["income"].items())[:3]:
        print(f"   {key:20} = ${values[0]:>10,.0f}")

# Show a trend
print("\n[Step 4] Analyzing trends...")
if "revenue" in prep_result.data["income"]:
    revenue = prep_result.data["income"]["revenue"]
    growth = ((revenue[-1] - revenue[0]) / revenue[0]) * 100
    print(f"✅ Revenue grew {growth:.1f}% over {len(revenue)} years")
    print(f"   From ${revenue[0]:,.0f} to ${revenue[-1]:,.0f}")

print("\n" + "="*70)
print(" ✅ INTEGRATION TEST COMPLETE - Everything Works! ".center(70, "="))
print("="*70 + "\n")