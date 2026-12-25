import sys


def main():
    line = sys.stdin.readline().strip('\n')
    
    stack = []  # Stack of (opening_bracket, position)
    
    i = 0
    in_quotes = False
    
    while i < len(line):
        char = line[i]
        
        # Track quote state - brackets between quotes are ignored
        if char == '"':
            in_quotes = not in_quotes
            i += 1
            continue
        
        # Ignore non-bracket characters when not in quotes
        if in_quotes:
            i += 1
            continue
        
        # Check for opening brackets
        if char == '(':
            stack.append(('(', i + 1))
        elif char == '[':
            stack.append(('[', i + 1))
        elif char == '{':
            stack.append(('{', i + 1))
        # Check for closing brackets
        elif char == ')':
            if not stack or stack[-1][0] != '(':
                print(i + 1)
                return
            stack.pop()
        elif char == ']':
            if not stack or stack[-1][0] != '[':
                print(i + 1)
                return
            stack.pop()
        elif char == '}':
            if not stack or stack[-1][0] != '{':
                print(i + 1)
                return
            stack.pop()
        
        i += 1
    
    # If there are still unmatched opening brackets at the end
    if stack:
        print("open")
    else:
        print("ok")


if __name__ == "__main__":
    main()
