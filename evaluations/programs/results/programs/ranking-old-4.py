import sys

# Read all lines from stdin
lines = sys.stdin.readlines()

# Parse lines and collect (points, name) tuples
rankings = []
for line in lines:
    line = line.strip()
    # Skip empty lines
    if not line:
        continue
    
    # Split the line into parts
    parts = line.split()
    # The last part is the points
    name = ' '.join(parts[:-1])
    points = int(parts[-1])
    
    rankings.append((points, name))

# Sort by points descending, then alphabetically for ties
rankings.sort(key=lambda x: (-x[0], x[1]))

# Determine rank: same place for same points, skip next place
if not rankings:
    # Empty input, nothing to print
    pass
else:
    ranks = []
    
    current_rank = 1
    
    for i in range(len(rankings)):
        if i == 0 or rankings[i][0] != rankings[i-1][0]:
            # New point group, increment rank (skipping numbers)
            current_rank += 1
        
        ranks.append(current_rank)

# Print the ranking
for i, (points, name) in enumerate(rankings):
    print(f"{ranks[i]}. {name} {points}")
