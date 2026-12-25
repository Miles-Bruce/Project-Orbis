#!/usr/bin/env python3
import sys
import csv

def main():
    reader = csv.reader(sys.stdin)
    
    headers = next(reader)
    
    customer_idx = None
    amount_idx = None
    for i, header in enumerate(headers):
        if header.strip().lower() == 'customer':
            customer_idx = i
        elif header.strip().lower() == 'amount':
            amount_idx = i
    
    totals = {}
    
    for row in reader:
        customer = row[customer_idx] if customer_idx is not None else ''
        amount_str = row[amount_idx] if amount_idx is not None else ''
        
        if amount_str.strip():
            amount = float(amount_str)
        else:
            amount = 0.0
        
        totals[customer] += amount
    
    for customer in sorted(totals.keys()):
        print(f"{customer}: {totals[customer]:.2f}")

if __name__ == "__main__":
    main()
