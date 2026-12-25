import sys
from collections import defaultdict


def parse_csv_line(line):
    """Parse a CSV line, handling quoted fields that may contain commas."""
    parts = []
    current_field = ''
    in_quotes = False
    i = 0
    
    while i < len(line):
        char = line[i]
        
        if char == '"' and (i == 0 or line[i-1] != '\\'):
            in_quotes = not in_quotes
        
        if in_quotes:
            current_field += char
        else:
            if char == ',':
                parts.append(current_field)
                current_field = ''
            else:
                current_field += char
        i += 1
    
    if current_field.strip():
        parts.append(current_field)
    
    # Strip surrounding quotes from fields that were enclosed in quotes
    for j in range(len(parts)):
        field = parts[j]
        if len(field) >= 2 and field[0] == '"' and field[-1] == '"':
            # Check if it's just an enclosing pair with no other outer quotes
            inner = field[1:-1]
            # If the inner content doesn't start/end with quotes, it's a simple enclosure
            if not (inner.startswith('"') or inner.endswith('\"')):
                parts[j] = inner
    
    return parts


def main():
    lines = sys.stdin.read().strip().split('\n')
    
    if not lines:
        return
    
    # Parse headers - find 'customer' and 'amount' columns
    headers = parse_csv_line(lines[0])
    customer_idx = None
    amount_idx = None
    
    for i, header in enumerate(headers):
        if header == 'customer':
            customer_idx = i
        elif header == 'amount':
            amount_idx = i
    
    # Initialize sums dictionary
    totals = defaultdict(float)
    
    # Process each data line
    for line in lines[1:]:
        if not line.strip():
            continue
        
        parts = parse_csv_line(line)
        
        if customer_idx is None or amount_idx is None:
            continue
        
        customer = parts[customer_idx].strip()
        amount_str = parts[amount_idx].strip() if amount_idx < len(parts) else ''
        
        # If value is empty, treat as 0. Empty means either whitespace-only
        # or explicitly "" (empty string in CSV terms)
        if not amount_str:
            current_amount = 0.0
        else:
            try:
                current_amount = float(amount_str)
            except ValueError:
                current_amount = 0.0
        
        totals[customer] += current_amount
    
    # Print results in alphabetical order, two decimal places
    for customer in sorted(totals.keys()):
        print(f"{customer}: {totals[customer]:.2f}")


if __name__ == '__main__':
    main()
