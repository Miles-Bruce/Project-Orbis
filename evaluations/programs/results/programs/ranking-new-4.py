import sys

# Read all lines from stdin
lines = sys.stdin.readlines()

# Parse each line
data = []
for line in lines:
    line = line.strip()
    if not line:  # Skip empty lines
        continue
    
    parts = line.split()
    name = ' '.join(parts[:-1])  # All but last part is the name
    points = int(parts[-1])  # Last part is points
    
    data.append((name, points))

# Sort by points descending, then by name ascending
data.sort(key=lambda x: (-x[1], x[0]))

# Assign ranks with skipping
rank = 1
rank_list = []
for i, (name, points) in enumerate(data):
    if i == 0 or data[i][1] != data[i-1][1]:
        rank = len(rank_list) + 1
    rank_list.append(rank)

# Print results
for i, (name, points) in enumerate(data):
    print(f"{rank_list[i]}. {name} {points}")
