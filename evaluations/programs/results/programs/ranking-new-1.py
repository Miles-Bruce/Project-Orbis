import sys

def main():
    # Read all lines from stdin and collect rankings
    rankings = []
    
    for line in sys.stdin:
        # Skip empty lines
        if not line.strip():
            continue
        
        # Parse the line - name is everything before the last number, points are the last word
        parts = line.split()
        
        try:
            # The points are the last token, name is everything before it
            points_str = parts[-1]
            points = int(points_str)
            
            # Name can have multiple words - join everything except the last token
            name_parts = parts[:-1]
            name = " ".join(name_parts) if name_parts else ""
            
            rankings.append((name, points))
        except ValueError:
            continue
    
    # Sort by points (descending), then by name (ascending for ties in alphabetical order)
    rankings.sort(key=lambda x: (-x[1], x[0]))
    
    # Assign ranks with skipping for ties
    # Rank = 1 + number of entries with strictly higher points
    rank = 1
    prev_points = None
    
    for name, points in rankings:
        # Count how many items have points strictly greater than current
        if prev_points is not None and points < prev_points:
            rank += sum(1 for n, p in rankings if p > points)
        
        print(f"{rank}. {name} {points}")
        prev_points = points

if __name__ == "__main__":
    main()
