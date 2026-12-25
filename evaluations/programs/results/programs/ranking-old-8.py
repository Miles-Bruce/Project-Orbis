#!/usr/bin/env python3
import sys

def main():
    # Read all input from stdin
    lines = sys.stdin.readlines()
    
    # Parse each line to extract name and points
    entries = []
    for line in lines:
        line = line.strip()
        # Skip empty lines
        if not line:
            continue
        
        # Split the line into parts
        parts = line.split()
        
        # The last part is the points (should be a whole number)
        name_parts = parts[:-1]  # Everything but the last part is the name
        points_str = parts[-1]   # The last part is the points
        
        # Convert points to integer
        points = int(points_str)
        
        # Join name parts back together
        name = ' '.join(name_parts)
        
        entries.append((points, name))
    
    # Sort by points descending, then by name ascending (alphabetical order)
    entries.sort(key=lambda x: (-x[0], x[1]))
    
    # Assign rankings with ties getting the same place and skipping numbers
    ranking_place = 1
    last_points = None
    
    for points, name in entries:
        if points != last_points:
            ranking_place += 1
        last_points = points
        
        print(f"{ranking_place}. {name} {points}")

if __name__ == "__main__":
    main()
