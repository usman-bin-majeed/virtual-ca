"""
Manual test — Ingestion Module
"""
import sys
sys.path.insert(0, "modules")

from ingestion import load_demo, load_upload, summarise

# ── Test 1: Load a demo file ──────────────────────────────────────────────────
print("\n" + "="*60)
print("TEST 1 — Loading Demo Files")
print("="*60)

for profile in ["healthy", "distressed", "recovering"]:
    result = load_demo(profile, demo_dir="data/demo")
    print(f"\n{profile.upper()}:")
    print(summarise(result))
    print(f"  Available statements: {result.available()}")
    print(f"  Years: {result.years}")
    if result.warnings:
        print(f"  Warnings: {result.warnings}")

# ── Test 2: Check actual data ─────────────────────────────────────────────────
print("\n" + "="*60)
print("TEST 2 — Inspecting Data Content")
print("="*60)

result = load_demo("healthy", demo_dir="data/demo")

# Look at income statement
income_df = result.data["income"]
print("\nIncome Statement columns:", income_df.columns.tolist())
print("\nFirst 5 rows:")
print(income_df.head())

# Look at balance sheet
balance_df = result.data["balance"]
print("\n\nBalance Sheet columns:", balance_df.columns.tolist())
print("\nFirst 5 rows:")
print(balance_df.head())

# ── Test 3: Upload simulation ─────────────────────────────────────────────────
print("\n" + "="*60)
print("TEST 3 — Upload Simulation (using demo file as upload)")
print("="*60)

# Simulate uploading the healthy company file
result_upload = load_upload("data/demo/demo_healthy_company.xlsx", 
                            filename="demo_healthy_company.xlsx")
print("\nUpload result:")
print(summarise(result_upload))

print("\n✅ All ingestion tests passed!\n")