import sys


def main():
    # Read all lines from stdin
    lines = sys.stdin.readlines()

    # Parse the input and store as (points, name) tuples
    data = []
    for line in lines:
        # Skip empty lines
        if not line.strip():
            continue

        parts = line.split()

        # The last part is points (whole number), rest is name
        if len(parts) < 2:
            continue

        name = ' '.join(parts[:-1])
        try:
            points = int(parts[-1])
        except ValueError:
            continue

        data.append((points, name))

    # Sort by points descending, then alphabetically ascending
    data.sort(key=lambda x: (-x[0], x[1]))

    # Generate rankings with skip (same place for equal points)
    ranking = 1
    for i, (points, name) in enumerate(data):
        if i > 0 and points != data[i - 1][0]:
            ranking = i + 1
        print(f"{ranking}. {name} {points}")


if __name__ == "__main__":
    main()
