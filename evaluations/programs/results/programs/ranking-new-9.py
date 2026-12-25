import sys

def main():
    # Read input and parse
    entries = []
    for line in sys.stdin:
        line = line.strip()
        if not line:  # Skip empty lines
            continue
        
        parts = line.split()
        name = " ".join(parts[:-1])
        points = int(parts[-1])
        
        entries.append((points, name))
    
    # Sort by points descending, then by name ascending for ties
    entries.sort(key=lambda x: (-x[0], x[1]))
    
    if not entries:
        return
    
    # Generate ranking with skipped places for ties
    rank = 1
    result_lines = []
    
    i = 0
    while i < len(entries):
        current_points = entries[i][0]
        
        # Find all entries with the same points (same rank)
        group = []
        j = i
        while j < len(entries) and entries[j][0] == current_points:
            group.append(entries[j])
            j += 1
        
        count = len(group)
        
        # Assign rank to all in this group, then skip count-1 ranks
        for k, entry in enumerate(group):
            result_lines.append(f"{rank}. {entry[1]} {current_points}")
        
        rank += count
    
    for line in result_lines:
        print(line)

if __name__ == "__main__":
    main()
