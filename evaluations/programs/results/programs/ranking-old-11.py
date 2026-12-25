#!/usr/bin/env python3
import sys

def main():
    # Read all lines from stdin
    lines = sys.stdin.readlines()
    
    # Parse each line into (name, points)
    entries = []
    for line in lines:
        line = line.strip()
        # Skip empty lines
        if not line:
            continue
        # Split the line - last part is points, rest is name
        parts = line.split()
        if len(parts) < 2:
            continue  # Skip invalid lines
        name = ' '.join(parts[:-1])
        points = int(parts[-1])
        entries.append((name, points))
    
    # Sort by points (descending), then by name (ascending) for equal points
    entries.sort(key=lambda x: (-x[1], x[0]))
    
    # Generate ranking with skipped places
    rank = 1
    prev_points = None
    
    for i, (name, points) in enumerate(entries):
        if points != prev_points:
            # New distinct point group - increment rank for each skipped place
            # Count how many distinct groups we've seen so far
            rank = i + 1
        
        print(f"{rank}. {name} {points}")
        prev_points = points

if __name__ == "__main__":
    main()
