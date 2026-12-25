import sys

def main():
    line = sys.stdin.readline()
    if not line or len(line) == 0:
        return
    
    # Remove trailing newline character if present
    if line.endswith('\n'):
        line = line[:-1]
    
    # Track if we're inside a double-quoted string
    in_quotes = False
    
    # Stack to track opening brackets and their positions
    stack = []  # Each element is (bracket_char, position)
    
    for i, char in enumerate(line):
        pos = i + 1  # 1-indexed
        
        # Check if we're inside quotes - toggle quote state
        if char == '"':
            in_quotes = not in_quotes
            continue
        elif in_quotes:
            continue
        
        # Handle brackets outside quotes
        if char == '(':
            stack.append(('(', pos))
        elif char == ')':
            if not stack or stack[-1][0] != '(':
                print(pos)
                return
            else:
                stack.pop()
        elif char == '[':
            stack.append(['[', pos])
        elif char == ']':
            if not stack or stack[-1][0] != '[':
                print(pos)
                return
            else:
                stack.pop()
        elif char == '{':
            stack.append(('{', pos))
        elif char == '}':
            if not stack or stack[-1][0] != '{':
                print(pos)
                return
            else:
                stack.pop()
    
    # After scanning, check if there are unmatched opening brackets
    if len(stack) > 0:
        print('open')
    else:
        print('ok')

if __name__ == "__main__":
    main()
