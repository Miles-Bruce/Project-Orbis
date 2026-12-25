#!/usr/bin/env python3
import sys
from csv import DictReader

# Read all input from stdin
reader = DictReader(sys.stdin)

# Initialize a dictionary to store totals
customer_totals = {}

for row in reader:
    # Get customer name and amount (handle them regardless of column order)
    customer = row.get('customer', '').strip()
    if not customer:
        continue  # Skip rows without a customer name
    
    amount_str = row.get('amount', '')
    
    # Parse the amount, treating empty or non-numeric as 0
    try:
        if amount_str.strip():
            amount = float(amount_str.strip())
        else:
            amount = 0.0
    except ValueError:
        amount = 0.0
    
    # Add to total
    if customer in customer_totals:
        customer_totals[customer] += amount
    else:
        customer_totals[customer] = amount

# Sort customers alphabetically and print
for customer in sorted(customer_totals.keys()):
    print(f"{customer}: {customer_totals[customer]:.2f}")
