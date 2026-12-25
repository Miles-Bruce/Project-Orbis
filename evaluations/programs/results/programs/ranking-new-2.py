import sys

def main():
    # Read all lines from stdin
    lines = sys.stdin.readlines()
    
    # Parse entries and collect them
    entries = []
    for line in lines:
        line = line.strip()
        if not line:  # Skip empty lines
            continue
        
        parts = line.split()
        name = ' '.join(parts[:-1])  # All but last part is the name
        points = int(parts[-1])      # Last part is points
        
        entries.append((points, name))
    
    # Sort by points descending, then by name ascending (for alphabetical order)
    entries.sort(key=lambda x: (-x[0], x[1]))
    
    # Generate ranking with proper place numbering
    # Equal points get the same place, and next place is skipped
    place = 1
    prev_points = None
    
    for points, name in entries:
        # If we have different points from previous, increment place count
        if prev_points is not None and points != prev_points:
            place += 1
        
        print(f"{place}. {name} {points}")
        prev_points = points

if __name__ == "__main__":
    main()
