import sys

def solve():
    line = sys.stdin.readline()
    
    # Find positions of opening brackets outside quotes
    open_brackets = []  # list of (position, type)
    close_brackets = []  # list of (position, type)
    
    in_quote = False
    for i, ch in enumerate(line):
        if ch == '"':
            in_quote = not in_quote
            continue
        elif ch in '([{':
            open_brackets.append((i, ch))
        elif ch in ')]}' and not in_quote:
            close_brackets.append((i, ch))
    
    # Stack of opening bracket characters (and positions for output)
    stack = []  # [(char, position), ...]
    
    first_wrong_pos = None
    
    # Process closing brackets in order of their appearance
    sorted_close_indices = sorted([p for p, _ in close_brackets])
    for pos in sorted_close_indices:
        ch = next((c[1] for c in close_brackets if c[0] == pos), '?')
        
        # Check against the last opening bracket on stack
        if stack:
            last_open_char, last_open_pos = stack[-1]
            if ch == ')' and last_open_char != '(':
                first_wrong_pos = pos + 1
                break
            elif ch == ']' and last_open_char != '[':
                first_wrong_pos = pos + 1
                break
            elif ch == '}' and last_open_char != '{':
                first_wrong_pos = pos + 1
                break
            else:
                stack.pop()
        else:
            # Closing bracket with no matching opening - it's the first wrong
            first_wrong_pos = pos + 1
            break
    
    if first_wrong_pos is not None:
        print(first_wrong_pos)
    elif stack:
        # Stack not empty - unmatched open brackets remain
        print("open")
    else:
        print("ok")

if __name__ == "__main__":
    solve()
