import sys
from collections import defaultdict

def parse_csv(line):
    """Parse a CSV line that may have quoted values with commas."""
    result = []
    current = ""
    in_quotes = False
    
    for char in line:
        if char == '"':
            # If we see an even number of quotes, we're entering the quote
            # If we see another double-quote, it escapes itself (common in CSV)
            result.append(current.strip())
            current = ""
        elif char == ',' and not in_quotes:
            result.append(current.strip('"'))
            current = ""
        else:
            current += char
    
    # Append the last element
    result.append(current.strip('"'))
    
    return result

def main():
    # Read all input from stdin
    lines = sys.stdin.readlines()
    
    # Skip header, parse first line to find column indices
    if not lines:
        return
    
    header = parse_csv(lines[0])
    customer_idx = header.index('customer')
    amount_idx = header.index('amount')
    
    # Initialize sums dictionary
    sums = defaultdict(float)
    
    # Process data lines
    for line in lines[1:]:
        if not line.strip():
            continue
        
        parts = parse_csv(line)
        
        # Parse customer and amount
        customer = parts[customer_idx]
        amount_str = parts[amount_idx]
        
        # Empty amount counts as 0
        if not amount_str or amount_str == '':
            amount = 0.0
        else:
            try:
                amount = float(amount_str)
            except ValueError:
                amount = 0.0
        
        sums[customer] += amount
    
    # Print in alphabetical order with two decimal places
    for customer in sorted(sums.keys()):
        print(f"{customer}: {sums[customer]:.2f}")

if __name__ == "__main__":
    main()
