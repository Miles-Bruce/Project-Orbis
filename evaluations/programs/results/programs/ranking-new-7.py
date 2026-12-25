import sys

def main():
    rankings = []
    
    for line in sys.stdin:
        # Skip empty lines
        if not line.strip():
            continue
        
        parts = line.split()
        name = parts[0]
        points = int(parts[-1])
        
        rankings.append((points, name))
    
    # Sort by points descending, then by name ascending (alphabetical)
    rankings.sort(key=lambda x: (-x[0], x[1]))
    
    # Assign ranks with skipping
    rank = 1
    for i in range(len(rankings)):
        points_i = rankings[i][0]
        if i == 0 or points_i != rankings[i-1][0]:
            rank = i + 1
        
        print(f"{rank}. {rankings[i][1]} {points_i}")

if __name__ == "__main__":
    main()
