import sys
import csv

# Read all lines from stdin
lines = sys.stdin.readlines()

# Use csv reader to handle the parsing properly (handles quoted values with commas)
reader = csv.reader(lines)

# Get headers
headers = next(reader)

# Find indices of customer and amount columns
try:
    customer_idx = headers.index('customer')
    amount_idx = headers.index('amount')
except ValueError:
    # If not found, exit
    sys.exit(1)

# Dictionary to sum amounts per customer
totals = {}

for row in reader:
    if len(row) > max(customer_idx, amount_idx):
        customer = row[customer_idx]
        amount_str = row[amount_idx].strip()
        
        # Empty amount counts as 0
        if amount_str == '':
            amount = 0.0
        else:
            try:
                amount = float(amount_str)
            except ValueError:
                amount = 0.0
        
        # Sum the amounts
        if customer not in totals:
            totals[customer] = 0.0
        totals[customer] += amount

# Print results in alphabetical order
for customer in sorted(totals.keys()):
    print(f"{customer}: {totals[customer]:.2f}")
