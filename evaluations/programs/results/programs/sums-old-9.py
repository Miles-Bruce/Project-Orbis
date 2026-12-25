#!/usr/bin/env python3
import sys
import csv
from io import StringIO

# Read all input from stdin
input_data = sys.stdin.read()

# Parse CSV data - the csv module handles quoted fields with commas automatically
reader = csv.DictReader(StringIO(input_data))

# Dictionary to accumulate amounts per customer
customer_totals = {}

# Process each row
for row in reader:
    # Get customer and amount columns (using exact names)
    customer = row['customer']
    amount_str = row['amount'].strip()
    
    # Remove surrounding quotes from amount if present
    if amount_str.startswith('"') and amount_str.endswith('"'):
        amount_str = amount_str[1:-1]
    
    # Treat empty amounts as 0
    try:
        amount = float(amount_str) if amount_str else 0.0
    except ValueError:
        amount = 0.0
    
    # Add to total
    customer_totals[customer] = customer_totals.get(customer, 0.0) + amount

# Sort customers alphabetically and print results
for customer in sorted(customer_totals.keys()):
    print(f"{customer}: {customer_totals[customer]:.2f}")
