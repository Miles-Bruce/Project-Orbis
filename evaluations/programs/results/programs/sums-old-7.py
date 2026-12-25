import sys


def parse_csv_line(line):
    """Parse a CSV line handling quoted values that may contain commas."""
    result = []
    current_field = ""
    in_quotes = False
    
    for char in line:
        if char == '"':
            in_quotes = not in_quotes
        elif char == ',' and not in_quotes:
            result.append(current_field)
            current_field = ""
        else:
            current_field += char
    
    result.append(current_field)
    return result


def main():
    reader = sys.stdin
    
    # Read header line
    try:
        headers_line = next(reader).strip()
    except StopIteration:
        return
    
    headers = parse_csv_line(headers_line)
    
    if not headers:
        return
    
    # Find customer and amount column indices (case-insensitive)
    customer_idx = -1
    amount_idx = -1
    
    for i, h in enumerate(headers):
        h_lower = h.lower().strip()
        if h_lower == 'customer':
            customer_idx = i
        elif h_lower == 'amount':
            amount_idx = i
    
    # Process data lines
    customers = {}
    
    for line in reader:
        line = line.strip()
        if not line:
            continue
        
        fields = parse_csv_line(line)
        
        if customer_idx != -1 and amount_idx != -1:
            customer_name = fields[customer_idx].strip('"').strip()
            
            if not customer_name:
                continue
            
            # Get amount (handle empty values)
            amount = 0.0
            if amount_idx < len(fields):
                amount_str = fields[amount_idx].strip('"')
                if amount_str:
                    try:
                        amount = float(amount_str)
                    except ValueError:
                        amount = 0.0
            
            customers[customer_name] = customers.get(customer_name, 0.0) + amount
    
    # Sort customers alphabetically and print
    for customer in sorted(customers.keys()):
        print(f"{customer}: {customers[customer]:.2f}")


if __name__ == "__main__":
    main()
