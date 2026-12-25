import sys


def parse_line(line):
    """Split CSV line handling quoted values with commas inside."""
    parts = []
    current = ""
    in_quotes = False
    
    for char in line:
        if char == '"':
            in_quotes = not in_quotes
        elif char == ',' and not in_quotes:
            parts.append(current)
            current = ""
        else:
            current += char
    
    parts.append(current)
    return parts


def main():
    lines = sys.stdin.read().strip().splitlines()
    
    if not lines:
        return
    
    # Parse header
    headers = parse_line(lines[0])
    
    # Find column indices
    customer_idx = None
    amount_idx = None
    
    for i, h in enumerate(headers):
        if 'customer' in h.lower():
            customer_idx = i
        if 'amount' in h.lower():
            amount_idx = i
    
    # Initialize sum dict
    totals = {}
    
    # Process data rows
    for line in lines[1:]:
        if not line.strip():
            continue
        
        parts = parse_line(line)
        
        customer_name = None
        amount_val = None
        
        if customer_idx is not None and len(parts) > customer_idx:
            val = parts[customer_idx].strip('"')
            customer_name = val.strip()
        
        if amount_idx is not None and len(parts) > amount_idx:
            val = parts[amount_idx].strip('"')
            amount_val = 0.0 if not val or val == '' else float(val)
        
        if customer_name is not None:
            totals[customer_name] = totals.get(customer_name, 0.0) + amount_val
    
    # Sort alphabetically and print with 2 decimals
    for name in sorted(totals.keys()):
        print(f"{name}: {totals[name]:.2f}")


if __name__ == "__main__":
    main()
