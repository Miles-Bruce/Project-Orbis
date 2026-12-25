import sys


def main():
    lines = sys.stdin.read().splitlines()
    
    entries = []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        
        parts = line.split()
        
        if len(parts) < 2:
            continue
        
        try:
            points = int(parts[-1])
            name = ' '.join(parts[:-1])
        except ValueError:
            continue
        
        entries.append((name, points))
    
    # Sort by points descending, then by name ascending
    entries.sort(key=lambda x: (-x[1], x[0]))
    
    if not entries:
        return
    
    ranks = []
    rank = 1
    for i, (name, points) in enumerate(entries):
        if points != entries[i - 1][1]:
            rank = i + 1
        ranks.append(rank)
    
    for i, (name, points) in enumerate(entries):
        print(f"{ranks[i]}. {name} {points}")


if __name__ == "__main__":
    main()
