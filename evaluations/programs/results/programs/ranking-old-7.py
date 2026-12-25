import sys


def main():
    # Read all lines from stdin
    lines = sys.stdin.read().splitlines()
    
    # Parse each line to extract name and points
    entries = []
    for line in lines:
        line = line.strip()
        # Skip empty lines
        if not line:
            continue
        
        # Split the line into words, with last being points
        parts = line.split()
        name = ' '.join(parts[:-1])
        points = int(parts[-1])
        entries.append((points, name))
    
    # Sort by points descending, then by name alphabetically ascending
    entries.sort(key=lambda x: (-x[0], x[1]))
    
    # Generate rankings with skip numbering (equal points get same place)
    ranking = 1
    previous_points = None
    for points, name in entries:
        if points != previous_points:
            ranking += 1
            previous_points = points
        
        print(f"{ranking}. {name} {points}")


if __name__ == "__main__":
    main()
