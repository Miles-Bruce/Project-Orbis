#!/usr/bin/env python3
import sys
import csv

# Read from stdin
reader = csv.reader(sys.stdin)

# Get header row to find column indices
header = next(reader)
customer_idx = header.index('customer')
amount_idx = header.index('amount')

# Process data rows
customer_totals = {}
for row in reader:
    if len(row) <= max(customer_idx, amount_idx):
        continue
    
    customer = row[customer_idx]
    amount_str = row[amount_idx]
    
    # Handle empty amounts as 0
    if not amount_str.strip():
        amount = 0
    else:
        try:
            amount = float(amount_str)
        except ValueError:
            amount = 0
    
    customer_totals[customer] += amount

# Sort customers alphabetically and print
for customer in sorted(customer_totals.keys()):
    print(f"{customer}: {customer_totals[customer]:.2f}")
