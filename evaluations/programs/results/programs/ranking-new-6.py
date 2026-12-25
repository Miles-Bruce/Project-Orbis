import sys

# Read all lines from stdin
lines = sys.stdin.readlines()

# Process each line to extract name and points
data = []
for line in lines:
    # Skip empty lines
    if not line.strip():
        continue
    
    # Split the line - the last part is points, the rest is the name
    parts = line.rsplit(' ', 1)
    if len(parts) != 2:
        continue
    
    name = parts[0]
    try:
        points = int(parts[1])
    except ValueError:
        continue
    
    # Store as (name, points)
    data.append((name, points))

# Sort by points descending, then by name ascending (alphabetical)
data.sort(key=lambda x: (-x[1], x[0]))

# Generate rankings with proper numbering (skip gaps for equal places)
output = []
rank = 1
prev_points = None

for name, points in data:
    if prev_points is not None and points != prev_points:
        rank += 1
    
    output.append(f"{rank}.{name} {points}")
    prev_points = points

print('\n'.join(output))
