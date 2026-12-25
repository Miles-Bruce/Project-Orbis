import sys

def solve():
    line = sys.stdin.readline()
    
    stack = []  # Stack of opening bracket characters
    in_quotes = False
    
    for i, char in enumerate(line):
        # Check for quote boundaries
        if char == '"':
            in_quotes = not in_quotes
            continue
        
        # Skip if inside quotes
        if in_quotes:
            continue
        
        # Processing brackets
        if char in '([{':
            stack.append(char)
        elif char in ')]}' and len(stack) > 0:
            expected_opening = pairs[char]
            if stack[-1] == expected_opening:
                stack.pop()
            else:
                # Wrong bracket at this position (1-indexed)
                print(i + 1)
                return
        elif char in ')]}' and len(stack) == 0:
            # Closing bracket with no opening, position is 1-indexed
            print(i + 1)
            return
    
    # Check if stack is empty at the end
    if len(stack) == 0:
        print("ok")
    else:
        print("open")

pairs = {')': '(', ']': '[', '}': '{'}

if __name__ == "__main__":
    solve()
