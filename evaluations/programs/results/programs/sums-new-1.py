import sys
from collections import defaultdict


def parse_csv_line(line):
    """Parse a CSV line, handling quoted fields that may contain commas."""
    result = []
    current = ''
    in_quotes = False
    for char in line:
        if char == '"':
            in_quotes = not in_quotes
        elif char == ',' and not in_quotes:
            result.append(current)
            current = ''
        else:
            current += char
    result.append(current)
    return result


def parse_amount(value):
    """Parse amount, returning 0 for empty values."""
    if not value or value.strip() == '':
        return 0.0
    try:
        return float(value.strip('"'))
    except ValueError:
        return 0.0


def main():
    totals = defaultdict(float)
    first_line = True
    
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        
        fields = parse_csv_line(line)
        
        if first_line:
            # Find customer and amount column indices
            col_customer = None
            col_amount = None
            for i, field in enumerate(fields):
                field_lower = field.lower()
                if field_lower == 'customer':
                    col_customer = i
                elif field_lower == 'amount':
                    col_amount = i
            first_line = False
        else:
            # Parse customer and amount values
            if col_customer is not None and col_amount is not None:
                if col_customer < len(fields) and col_amount < len(fields):
                    customer = fields[col_customer].strip('"')
                    amount = parse_amount(fields[col_amount])
                    totals[customer] += amount
    
    # Print results in alphabetical order
    for customer in sorted(totals.keys()):
        print(f"{customer}: {totals[customer]:.2f}")


if __name__ == "__main__":
    main()
