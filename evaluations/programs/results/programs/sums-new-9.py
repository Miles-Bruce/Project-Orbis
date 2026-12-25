import sys
import csv
from io import StringIO


def main():
    # Create a StringIO to feed stdin lines into CSV parser
    input_stream = StringIO(sys.stdin.read())
    
    reader = csv.reader(input_stream)
    
    # Parse headers to find customer and amount columns
    headers = next(reader)
    customer_col = headers.index('customer')
    amount_col = headers.index('amount')
    
    # Dictionary to sum amounts per customer
    sums = {}
    
    for row in reader:
        if not row:
            continue
        
        customer = row[customer_col].strip('"')
        amount_str = row[amount_col].strip('"')
        
        # Empty amount counts as 0
        try:
            amount = float(amount_str) if amount_str else 0.0
        except ValueError:
            amount = 0.0
        
        sums[customer] = sums.get(customer, 0.0) + amount
    
    # Sort alphabetically and print with two decimal places
    for customer in sorted(sums.keys()):
        print(f"{customer}: {sums[customer]:.2f}")


if __name__ == "__main__":
    main()
