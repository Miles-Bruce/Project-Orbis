#!/usr/bin/env python3
import sys
import csv
from io import StringIO

def main():
    input_data = sys.stdin.read()
    
    reader = csv.DictReader(StringIO(input_data))
    
    if not reader.fieldnames:
        return
    
    customer_idx = None
    amount_idx = None
    
    for i, col in enumerate(reader.fieldnames):
        if col.lower() == 'customer':
            customer_idx = i
        if col.lower() == 'amount':
            amount_idx = i
    
    sums = {}
    
    for row in reader:
        customer_name = row.get('customer', '')
        
        amount_str = row.get('amount', '')
        try:
            amount = float(amount_str) if amount_str.strip() else 0.0
        except ValueError:
            amount = 0.0
        
        if customer_name:
            sums[customer_name] = sums.get(customer_name, 0.0) + amount
    
    for customer in sorted(sums.keys()):
        total = sums[customer]
        print(f"{customer}: {total:.2f}")

if __name__ == "__main__":
    main()
