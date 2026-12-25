import sys


def main():
    # Read all lines from stdin
    entries = []
    for line in sys.stdin:
        line = line.strip()
        if not line:  # Skip empty lines
            continue
        
        # Split the line - last word is points, rest is name
        parts = line.split()
        name = ' '.join(parts[:-1])
        points = int(parts[-1])
        
        entries.append((points, name))
    
    # Sort by points (descending), then by name (ascending) for ties
    entries.sort(key=lambda x: (-x[0], x[1]))
    
    # Generate rankings with proper tie handling (equal points get same rank, skip next rank)
    ranking = 1
    previous_points = None
    
    for points, name in entries:
        if points != previous_points:
            # New group of points, increment rank
            previous_points = points
        
        print(f"{ranking}. {name} {points}")


if __name__ == "__main__":
    main()
