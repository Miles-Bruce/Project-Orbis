import sys
from collections import defaultdict

def main():
    lines = sys.stdin.read().strip().splitlines()
    
    if not lines:
        return
    
    # Find column indices for 'customer' and 'amount'
    headers = lines[0].strip().split(',')
    customer_idx = headers.index('customer')
    amount_idx = headers.index('amount')
    
    # Initialize amounts dictionary
    amounts = defaultdict(float)
    
    # Parse CSV with potential quoted fields containing commas
    def parse_line(line):
        parts = []
        current = ''
        in_quotes = False
        for char in line:
            if char == '"':
                in_quotes = not in_quotes
            elif char == ',' and not in_quotes:
                parts.append(current)
                current = ''
            else:
                current += char
        parts.append(current)
        return parts
    
    # Process data rows
    for line in lines[1:]:
        if not line.strip():
            continue
            
        parts = parse_line(line)
        if len(parts) > max(customer_idx, amount_idx):
            customer = parts[customer_idx].strip().strip('"')
            amount_val = parts[amount_idx].strip().strip('"')
            
            if amount_val == '' or amount_val.upper() == 'EMPTY':
                amount_sum = 0.0
            else:
                try:
                    amount_sum = float(amount_val)
                except ValueError:
                    amount_sum = 0.0
            
            amounts[customer] += amount_sum
    
    # Sort alphabetically and print with 2 decimals
    for customer in sorted(amounts.keys()):
        print(f"{customer}: {amounts[customer]:.2f}")

if __name__ == "__main__":
    main()
