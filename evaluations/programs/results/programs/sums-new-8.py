import csv
import sys
from collections import defaultdict

def main():
    # Read all input from stdin using csv module to handle quoted values with commas
    reader = csv.reader(sys.stdin)
    
    # Get column names (first line)
    headers = next(reader)
    
    # Find indices of 'customer' and 'amount' columns (case-insensitive, strip whitespace)
    customer_idx = None
    amount_idx = None
    
    for i, header in enumerate(headers):
        header_clean = header.strip().lower()
        if header_clean == 'customer':
            customer_idx = i
        elif header_clean == 'amount':
            amount_idx = i
    
    # Validate that both columns exist
    if customer_idx is None or amount_idx is None:
        raise ValueError("Must have both 'customer' and 'amount' columns")
    
    # Initialize dictionary to sum amounts per customer
    totals = defaultdict(float)
    
    # Process data rows
    for row in reader:
        if len(row) <= max(customer_idx, amount_idx):
            continue
        
        customer = row[customer_idx]
        
        # Get the amount - handle case where row may have more columns
        amount_str = row[amount_idx].strip() if len(row) > amount_idx else ''
        
        # Handle empty amounts as 0
        if not amount_str:
            amount = 0.0
        else:
            try:
                amount = float(amount_str)
            except ValueError:
                amount = 0.0
        
        totals[customer] += amount
    
    # Print results in alphabetical order, always 2 decimal places
    for customer in sorted(totals.keys()):
        print(f"{customer}: {totals[customer]:.2f}")

if __name__ == "__main__":
    main()
