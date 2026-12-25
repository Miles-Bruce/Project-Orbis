import sys

def parse_csv_line(line):
    """Parse a CSV line handling quoted values that may contain commas."""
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

def strip_quotes(s):
    """Strip surrounding quotes from a string."""
    if s.startswith('"') and s.endswith('"') and len(s) > 0:
        return s[1:-1]
    return s.strip()

def main():
    content = sys.stdin.read().strip()
    if not content:
        return
    
    lines = content.split('\n')
    
    # Parse headers from first line
    headers = parse_csv_line(lines[0])
    
    # Find customer and amount column indices (case-sensitive matching)
    try:
        customer_idx = headers.index('customer')
        amount_idx = headers.index('amount')
    except ValueError as e:
        print(f"Error: {e}")
        return
    
    # Sum amounts by customer
    totals = {}
    
    for line in lines[1:]:
        if not line.strip():
            continue
        
        fields = parse_csv_line(line)
        
        try:
            # Get customer and amount values
            customer = strip_quotes(fields[customer_idx])
            amount_str = fields[amount_idx]
            
            # Clean up quoted values for customer name - remove surrounding quotes if present
            if customer.startswith('"') and customer.endswith('"') and len(customer) > 0:
                customer = customer[1:-1]
            
            # Handle empty amount as 0.0 - check if field is empty or only whitespace
            elif not amount_str.strip():
                amount = 0.0
            else:
                try:
                    amount = float(amount_str)
                except ValueError:
                    amount = 0.0
            
            totals[customer] = totals.get(customer, 0.0) + amount
        
        except (IndexError, ValueError):
            continue
    
    # Print in alphabetical order with exactly 2 decimal places
    for customer in sorted(totals.keys()):
        print(f"{customer}: {totals[customer]:.2f}")

if __name__ == "__main__":
    main()
