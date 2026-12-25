import sys


def parse_csv_line(line):
    """Parse a CSV line, handling quoted fields with commas."""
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
    headers_line = reader.readline()
    if not headers_line or not headers_line.strip():
        return

    headers = parse_csv_line(headers_line)

    customer_col = -1
    amount_col = -1

    for i, col in enumerate(headers):
        if 'customer' in col.lower():
            customer_col = i
        elif 'amount' in col.lower():
            amount_col = i

    # Process data rows
    customers = {}

    for line in reader:
        line = line.strip()
        if not line:
            continue

        row = parse_csv_line(line)

        try:
            customer = row[customer_col]
            amount_str = row[amount_col].strip()

            # Handle empty or non-numeric amounts
            if not amount_str:
                amount = 0.0
            else:
                amount = float(amount_str)

            customers[customer] = customers.get(customer, 0.0) + amount
        except (IndexError, ValueError, TypeError):
            continue

    # Print in alphabetical order with two decimals
    for customer in sorted(customers.keys()):
        print(f"{customer}: {customers[customer]:.2f}")


if __name__ == "__main__":
    main()
