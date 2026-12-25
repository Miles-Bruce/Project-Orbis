#!/usr/bin/env python3
import csv
import sys

def main():
    totals = {}
    
    # Read all input from stdin
    reader = csv.DictReader(sys.stdin)
    
    # Find column indices for customer and amount
    fieldnames = reader.fieldnames
    try:
        customer_idx = fieldnames.index('customer')
        amount_idx = fieldnames.index('amount')
    except ValueError:
        sys.exit(1)
    
    # Process each row
    for row in reader:
        customer = row['customer']
        amount_str = row['amount']
        
        # Parse amount - empty or invalid values count as 0
        try:
            if amount_str.strip() == '':
                amount = 0.0
            else:
                amount = float(amount_str)
            totals[customer] = totals.get(customer, 0.0) + amount
        except (ValueError, TypeError):
            pass
    
    # Sort customers alphabetically and print
    for customer in sorted(totals.keys()):
        total = totals[customer]
        print(f"{customer}: {total:.2f}")

if __name__ == "__main__":
    main()
