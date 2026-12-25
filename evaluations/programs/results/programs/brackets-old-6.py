import sys

def main():
    line = sys.stdin.readline()
    
    in_quotes = False
    stack = []  # Store (bracket_type, position) tuples
    
    for i, char in enumerate(line):
        pos = i + 1  # 1-indexed
        
        if char == '"':
            in_quotes = not in_quotes
            continue
        
        if in_quotes:
            continue
        
        if char in '([{':
            stack.append((char, pos))
        elif char in ')]}':
            if not stack:
                print(pos)
                return
            
            top_bracket, _ = stack[-1]
            expected = {'(': ')', '[': ']', '{': '}'}[top_bracket]
            
            if char != expected:
                print(pos)
                return
            
            stack.pop()
    
    if stack:
        print("open")
    else:
        print("ok")

if __name__ == "__main__":
    main()
