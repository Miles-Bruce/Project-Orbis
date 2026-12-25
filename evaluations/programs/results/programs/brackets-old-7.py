import sys

def main():
    line = sys.stdin.readline()
    if not line:
        return
    
    in_quotes = False
    stack = []
    
    for i, ch in enumerate(line):
        pos = i + 1  # 1-indexed
        
        # Handle double quotes - ignore brackets between them
        if ch == '"':
            in_quotes = not in_quotes
            continue
        
        # Check for opening bracket
        if ch in '([{':
            stack.append(ch)
        # Check for closing bracket
        elif ch in ')]}':
            if not in_quotes:
                if stack:
                    top = stack[-1]
                    if (top == '(' and ch == ')') or \
                       (top == '[' and ch == ']') or \
                       (top == '{' and ch == '}'):
                        stack.pop()
                    else:
                        print(pos)
                        sys.exit(0)
                else:
                    print(pos)
                    sys.exit(0)
    
    if stack:
        print("open")
    else:
        print("ok")

if __name__ == "__main__":
    main()
