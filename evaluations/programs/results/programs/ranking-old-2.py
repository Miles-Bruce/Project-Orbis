import sys

def main():
    # Read all lines from stdin
    lines = sys.stdin.readlines()
    
    # Parse and sort entries
    # Each entry is (points, name)
    entries = []
    for line in lines:
        # Skip empty lines
        if not line.strip():
            continue
        
        # Split the line into parts
        parts = line.split()
        
        # Get the points (last word) and name (everything else)
        points = int(parts[-1])
        name = ' '.join(parts[:-1])
        
        entries.append((points, name))
    
    # Sort: most points first, then alphabetically by name
    sorted_entries = sorted(entries, key=lambda x: (-x[0], x[1]))
    
    # Generate ranking with skipped places
    place = 1
    result_lines = []
    for i, (points, name) in enumerate(sorted_entries):
        if i == 0:
            result_lines.append(f"{place}. {name} {points}")
            place += 1
        else:
            # Check if this person has different points than the previous one
            if sorted_entries[i-1][0] != points:
                # Different points - increment by more to skip
                place += 2
            else:
                # Same points - same rank
                pass
            result_lines.append(f"{place}. {name} {points}")
    
    for line in result_lines:
        print(line)

if __name__ == "__main__":
    main()
