
import sys
from collections import defaultdict


def parse_csv_line(line):
    """Parse a single CSV line, handling quoted fields with embedded commas."""
    fields = []
    current_field = ""
    in_quotes = False
    
    for char in line:
        if char == '"':
            in_quotes = not in_quotes
        elif char == ',' and not in_quotes:
            fields.append(current_field)
            current_field = ""
        else:
            current_field += char
    
    fields.append(current_field)
    return fields


def main():
    # Read all input from stdin
    content = sys.stdin.read()
    if not content.strip():
        return
    
    lines = content.strip().split('\n')
    
    if len(lines) < 1:
        return
    
    # Parse header to find column indices
    header = parse_csv_line(lines[0])
    customer_idx = None
    amount_idx = None
    
    for i, col in enumerate(header):
        if col.strip() == 'customer':
            customer_idx = i
        elif col.strip() == 'amount':
            amount_idx = i
    
    # Ensure both columns exist
    if customer_idx is None or amount_idx is None:
        return
    
    # Aggregate amounts per customer
    totals = defaultdict(float)
    
    for line in lines[1:]:
        fields = parse_csv_line(line)
        
        # Skip empty lines
        if not fields or all(f.strip() == '' for f in fields):
            continue
        
        if customer_idx < len(fields) and amount_idx < len(fields):
            customer = fields[customer_idx].strip()
            amount_str = fields[amount_idx].strip()
            
            # Empty amounts count as 0
            if not amount_str:
                total = 0.0
            else:
                try:
                    total = float(amount_str)
                except ValueError:
                    total = 0.0
            
            totals[customer] += total
    
    # Print in alphabetical order with two decimal places
    for customer in sorted(totals.keys()):
        print(f"{customer}: {totals[customer]:.2f}")


if __name__ == "__main__":
    main()
