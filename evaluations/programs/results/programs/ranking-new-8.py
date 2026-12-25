import sys

def main():
    entries = []
    for line in sys.stdin:
        line = line.strip()
        # Skip empty lines
        if not line:
            continue
        
        parts = line.split()
        name = ' '.join(parts[:-1])
        points = int(parts[-1])
        
        entries.append((points, name))
    
    # Sort by points descending, then name alphabetically ascending
    entries.sort(key=lambda x: (-x[0], x[1]))
    
    # Assign ranks with skipping (e.g., 1, 2, 2, 4)
    ranking = 1
    for i, (points, name) in enumerate(entries):
        if i == 0 or points != entries[i-1][0]:
            ranking = i + 1
        
        print(f"{ranking}. {name} {points}")

if __name__ == "__main__":
    main()
