import sys

def main():
    lines = sys.stdin.readlines()
    
    entries = []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        
        parts = line.split()
        name = ' '.join(parts[:-1])
        points = int(parts[-1])
        
        entries.append((name, points))
    
    entries.sort(key=lambda x: (-x[1], x[0]))
    
    ranking = []
    rank = 1
    
    for i, (name, points) in enumerate(entries):
        if i > 0 and entries[i][1] != entries[i-1][1]:
            rank = i + 1
        
        ranking.append((rank, name, points))
    
    for rank, name, points in ranking:
        print(f"{rank}. {name} {points}")

if __name__ == "__main__":
    main()
