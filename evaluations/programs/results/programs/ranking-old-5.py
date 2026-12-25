import sys

def main():
    # Read all lines from stdin
    lines = sys.stdin.read().split('\n')
    
    # Parse and collect data
    entries = []
    for line in lines:
        if not line.strip():  # Skip empty lines
            continue
        
        # Split the line into parts
        parts = line.split()
        
        # Last part is points, rest is name
        name = ' '.join(parts[:-1])
        points = int(parts[-1])
        
        entries.append((name, points))
    
    # Sort by points (descending), then alphabetically by name
    entries.sort(key=lambda x: (-x[1], x[0]))
    
    # Assign ranks with skipping and print
    if not entries:
        return
    
    rank = 1
    prev_points = None
    
    for name, points in entries:
        if points != prev_points:
            rank += 1
        
        print(f"{rank}. {name} {points}")
        prev_points = points

if __name__ == "__main__":
    main()
