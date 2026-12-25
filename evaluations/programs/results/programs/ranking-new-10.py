import sys

def main():
    # Read all lines from stdin
    lines = sys.stdin.read().strip().splitlines()
    
    # Parse each line into (name, points)
    entries = []
    for line in lines:
        if not line.strip():  # Skip empty lines
            continue
        
        parts = line.split()
        # Name is everything except the last word (which is points)
        name = ' '.join(parts[:-1])
        points = int(parts[-1])
        entries.append((name, points))
    
    # Sort by points descending, then by name ascending for ties
    entries.sort(key=lambda x: (-x[1], x[0]))
    
    # Calculate ranking with skipped numbers for equal points
    rankings = []
    place = 1
    
    i = 0
    while i < len(entries):
        points = entries[i][1]
        # Find the index of the last person with this points value
        j = i
        while j < len(entries) and entries[j][1] == points:
            j += 1
        
        count = j - i
        
        # Print place for all people at this rank
        for k in range(i, j):
            rankings.append(f"{place}. {entries[k][0]} {points}")
        
        i = j  # Move to next unique point value
        place += count
    
    # Print the rankings
    for line in rankings:
        print(line)

if __name__ == "__main__":
    main()
