#!/usr/bin/env python3
"""
Reads a CSV from stdin, sums amounts by customer, and prints totals.
"""
import sys


def parse_csv_line(line):
    """Parse a CSV line handling double-quoted fields with commas."""
    if not line.strip():
        return []
    
    result = []
    i = 0
    current_field = ""
    in_quotes = False
    
    while i < len(line):
        char = line[i]
        
        if char == '"':
            in_quotes = not in_quotes
            current_field += char
        elif char == ',' and not in_quotes:
            result.append(current_field)
            current_field = ""
        else:
            current_field += char
        
        i += 1
    
    result.append(current_field)
    
    return [f.strip().strip('"') for f in result]


def parse_csv(content):
    """Parse CSV content into rows."""
    lines = content.strip().split('\n')
    if not lines:
        return []
    
    return [parse_csv_line(line) for line in lines if line.strip()]


def main():
    csv_data = sys.stdin.read()
    rows = parse_csv(csv_data)
    
    if not rows:
        return
    
    # Get headers (first row)
    headers = rows[0]
    
    customer_idx = None
    amount_idx = None
    
    for i, header in enumerate(headers):
        if header.lower().strip() == 'customer':
            customer_idx = i
        elif header.lower().strip() == 'amount':
            amount_idx = i
    
    # Initialize customer sums
    totals = {}
    
    # Process data rows (skip header)
    for row in rows[1:]:
        if customer_idx is None or amount_idx is None:
            continue
        
        customer = row[customer_idx].strip() if customer_idx < len(row) else ''
        
        if customer not in totals:
            totals[customer] = 0.0
        
        if amount_idx < len(row):
            amount_str = row[amount_idx].strip()
            
            # Check for empty or non-numeric value (empty counts as 0)
            if amount_str == '':
                continue
            
            try:
                amount = float(amount_str)
                totals[customer] += amount
            except ValueError:
                # Non-numeric amount, treat as 0
                continue
    
    # Sort customers alphabetically and print
    for customer in sorted(totals.keys()):
        total = totals[customer]
        print(f"{customer}: {total:.2f}")


if __name__ == "__main__":
    main()
