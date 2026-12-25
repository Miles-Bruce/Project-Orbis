import sys
import csv
from io import StringIO

def main():
    # Read all input from stdin
    input_data = sys.stdin.read()
    
    lines = [line for line in input_data.strip().split('\n') if line]
    if not lines:
        return
    
    # Parse headers using csv module
    reader = csv.reader([lines[0]])
    columns = next(reader)
    
    # Find customer and amount column indices
    try:
        customer_col = columns.index('customer')
        amount_col = columns.index('amount')
    except ValueError:
        return
    
    # Process data rows and sum amounts per customer
    customer_totals = {}
    
    for line in lines[1:]:
        if not line.strip():
            continue
        
        parts = list(csv.reader([line]))[0]
        
        # Extract values - strip quotes and whitespace
        customer = parts[customer_col].strip()
        amount_str = parts[amount_col].strip()
        
        # Convert amount to float (empty or invalid counts as 0)
        try:
            if amount_str:
                amount = float(amount_str)
            else:
                amount = 0.0
        except ValueError:
            amount = 0.0
        
        customer_totals[customer] = customer_totals.get(customer, 0) + amount
    
    # Print in alphabetical order with two decimal places
    for customer in sorted(customer_totals.keys()):
        print(f"{customer}: {customer_totals[customer]:.2f}")

if __name__ == "__main__":
    main()
