import sys

def main():
    # Read all input lines and parse entries
    entries = []
    for line in sys.stdin:
        line = line.strip()
        # Skip empty lines
        if not line:
            continue
        
        # Split by whitespace to get name and points
        parts = line.split()
        
        # Need at least name and points
        if len(parts) < 2:
            continue
        
        # The last part is the number of points, everything else is the name
        name = ' '.join(parts[:-1])
        try:
            points = int(parts[-1])
        except ValueError:
            continue
        
        entries.append((name, points))
    
    if not entries:
        return
    
    # Sort by points (descending), then by name (ascending alphabetical)
    entries.sort(key=lambda x: (-x[1], x[0]))
    
    # Assign ranks with skipping for equal points
    rank = 1
    current_points = None
    entries_processed = 0
    
    for name, points in entries:
        entries_processed += 1
        
        # Only increment rank if we've encountered a different point value
        # The rank is: entries processed so far + number of groups before this one
        if current_points is not None and points != current_points:
            # Calculate how many unique ranks we've used
            rank = entries_processed
            current_points = points
        
        print(f"{rank}. {name} {points}")

if __name__ == "__main__":
    main()
