import sys

def main():
    lines = sys.stdin.read().splitlines()
    
    entries = []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        
        words = line.split()
        name = ' '.join(words[:-1])
        try:
            points = int(words[-1])
        except ValueError:
            continue
        
        entries.append((name, points))
    
    entries.sort(key=lambda x: (-x[1], x[0]))
    
    place = 1
    prev_points = None
    
    for name, points in entries:
        if points != prev_points:
            print(f"{place}. {name} {points}")
            place += 1
        prev_points = points

if __name__ == '__main__':
    main()
