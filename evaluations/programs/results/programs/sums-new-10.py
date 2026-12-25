#!/usr/bin/env python3
import sys
from io import StringIO
import csv

def main():
    # Read all input from stdin
    input_data = sys.stdin.read()
    
    # Parse CSV data
    reader = csv.reader(StringIO(input_data))
    
    # Get column names from first line
    headers = next(reader)
    
    # Find customer and amount column indices
    try:
        customer_idx = headers.index('customer')
        amount_idx = headers.index('amount')
    except ValueError:
        # If not found, use default positions
        customer_idx = 0
        amount_idx = 1
    
    # Dictionary to accumulate sums per customer
    totals = {}
    
    for row in reader:
        # Skip empty rows
        if not row:
            continue
        
        # Get customer name and amount (handle quoted values)
        customer_name = row[customer_idx]
        try:
            amount_str = row[amount_idx].strip()
            amount = float(amount_str) if amount_str else 0.0
        except ValueError:
            amount = 0.0
        
        # Add to totals
        if customer_name in totals:
            totals[customer_name] += amount
        else:
            totals[customer_name] = amount
    
    # Sort alphabetically and print
    for customer in sorted(totals.keys()):
        print(f"{customer}: {totals[customer]:.2f}")

if __name__ == "__main__":
    main()
