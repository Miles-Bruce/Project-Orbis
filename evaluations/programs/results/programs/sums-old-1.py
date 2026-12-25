import sys
from collections import defaultdict
import csv


def main():
    # Read input from stdin as CSV
    reader = csv.reader(sys.stdin)
    
    # Read header line to find column indices
    headers = next(reader)
    customer_idx = headers.index('customer')
    amount_idx = headers.index('amount')
    
    # Dictionary to accumulate amounts per customer
    totals = defaultdict(float)
    
    # Process data lines
    for line in reader:
        if not line:
            continue
        
        try:
            # Check if we have enough columns
            if len(line) > max(customer_idx, amount_idx):
                # Get customer and amount values
                customer = line[customer_idx]
                amount_str = line[amount_idx].strip().strip('"')  # Remove quotes
                
                # Parse amount (empty string counts as 0)
                try:
                    amount = float(amount_str) if amount_str else 0.0
                except ValueError:
                    amount = 0.0
                
                totals[customer] += amount
        except IndexError:
            continue
    
    # Sort customers alphabetically and print results
    for customer in sorted(totals.keys()):
        print(f"{customer}: {totals[customer]:.2f}")


if __name__ == "__main__":
    main()
