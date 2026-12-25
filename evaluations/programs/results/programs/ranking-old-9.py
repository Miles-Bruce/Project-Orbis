import sys

def main():
    entries = []
    
    # Read all input from stdin
    for line in sys.stdin:
        line = line.strip()
        # Skip empty lines
        if not line:
            continue
        
        # Parse the line - name (could have multiple words) and points (last word)
        parts = line.split()
        if len(parts) < 2:
            continue
        
        # The last part is the points, everything else is the name
        points_str = parts[-1]
        name = ' '.join(parts[:-1])
        
        try:
            points = int(points_str)
        except ValueError:
            continue
        
        entries.append((points, name))
    
    # Sort by points descending, then by name alphabetically ascending
    entries.sort(key=lambda x: (-x[0], x[1]))
    
    # Assign ranks with skipping for ties
    if not entries:
        return
    
    rank = 1
    for i, (points, name) in enumerate(entries):
        if i > 0 and points != entries[i-1][0]:
            rank = i + 1
        
        print(f"{rank}. {name} {entries[i][0]}")

if __name__ == "__main__":
    main()
