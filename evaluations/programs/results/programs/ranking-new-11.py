import sys

def main():
    entries = []
    for line in sys.stdin:
        line = line.strip()
        if not line:  # Skip empty lines
            continue
        
        parts = line.split()
        name = ' '.join(parts[:-1])  # All parts except last
        points = int(parts[-1])      # Last part is the points
        
        entries.append((name, points))
    
    # Sort by points descending, then by name alphabetically ascending
    entries.sort(key=lambda x: (-x[1], x[0]))
    
    # Assign ranks with skipping (e.g., 1, 2, 2, 4)
    for i, (name, points) in enumerate(entries):
        if i == 0:
            rank = i + 1
        else:
            prev_points = entries[i-1][1]
            if points != prev_points:
                rank = i + 1
            else:
                # Same rank as previous, skip to next place number
                pass
        
        print(f"{rank}. {name} {points}")


if __name__ == "__main__":
    main()
