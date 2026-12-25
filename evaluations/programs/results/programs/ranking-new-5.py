import sys

def main():
    lines = sys.stdin.readlines()
    entries = []
    
    for line in lines:
        line = line.strip()
        # Skip empty lines
        if not line:
            continue
        
        # Split the line - last word is points, rest is name
        parts = line.split()
        if len(parts) < 2:
            continue
            
        name = ' '.join(parts[:-1])
        points = int(parts[-1])
        
        entries.append((points, name))
    
    # Sort by points descending, then by name ascending (alphabetical)
    entries.sort(key=lambda x: (-x[0], x[1]))
    
    # Generate ranking with ties getting same place and skipping numbers
    rankings = []
    rank = 1
    prev_points = float('inf')
    
    for points, name in entries:
        if points != prev_points:
            rank += 1
        rankings.append(rank)
        prev_points = points
    
    # Print output in order of rank
    for i in range(len(entries)):
        print(f"{rankings[i]}. {entries[i][1]} {entries[i][0]}")

if __name__ == "__main__":
    main()
