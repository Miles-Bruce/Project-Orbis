import sys


def main():
    # Read all input lines
    entries = []
    for line in sys.stdin:
        line = line.strip()
        if not line:  # Skip empty lines
            continue
        
        parts = line.split()
        if len(parts) < 2:
            continue
        
        name = ' '.join(parts[:-1])
        points_str = parts[-1]
        
        try:
            points = int(points_str)
        except ValueError:
            continue
            
        entries.append((points, name))
    
    # Sort by points descending, then by name ascending (alphabetical)
    entries.sort(key=lambda x: (-x[0], x[1]))
    
    # Generate ranks with ties handled correctly (same rank for equal points, skip next)
    i = 0
    while i < len(entries):
        j = i + 1
        current_rank_points = entries[i][0]
        
        while j < len(entries) and entries[j][0] == current_rank_points:
            j += 1
        
        rank = i + 1
        for k in range(i, j):
            print(f"{rank}. {entries[k][1]} {entries[k][0]}")
        
        i = j


if __name__ == "__main__":
    main()
