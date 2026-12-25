#!/usr/bin/env python3
import csv
import sys
from collections import defaultdict

# Initialize dictionary for customer totals
totals = defaultdict(float)

# Read CSV from stdin
reader = csv.DictReader(sys.stdin)

# Process each row
for row in reader:
    # Get customer name (required, strip whitespace)
    customer_name = row.get('customer', '').strip()
    
    # Skip rows with no customer name
    if not customer_name:
        continue
    
    # Get amount and handle empty values
    amount_str = row.get('amount', '')
    if not amount_str or (isinstance(amount_str, str) and amount_str.strip() == ''):
        amount = 0.0
    else:
        try:
            amount = float(amount_str)
        except ValueError:
            amount = 0.0
    
    # Accumulate total for this customer
    totals[customer_name] += amount

# Sort customers alphabetically and print with two decimals
for customer in sorted(totals.keys()):
    print(f"{customer}: {totals[customer]:.2f}")
