import sys

def solve():
    line = sys.stdin.readline().strip()
    
    # First pass: identify which positions are inside double quotes
    in_quotes = False
    quoted_positions = set()
    for i, ch in enumerate(line):
        if ch == '"':
            in_quotes = not in_quotes
            if not in_quotes:
                quoted_positions.add(i)
    
    # Second pass: check brackets, skipping those inside quotes
    stack = []
    bracket_pairs = {'(': ')', '[': ']', '{': '}'}
    
    for i, ch in enumerate(line):
        # Skip brackets inside double quotes
        if i in quoted_positions:
            continue
        
        if ch in bracket_pairs:
            # Opening bracket
            stack.append(ch)  # Append the character, not the position
        elif ch in bracket_pairs.values():
            # Closing bracket
            if not stack:
                # No opening bracket to match
                print(i + 1)
                return
            
            expected = bracket_pairs[stack[-1]]
            if ch != expected:
                # Mismatched bracket
                print(i + 1)
                return
            
            stack.pop()
    
    if stack:
        # Unclosed opening bracket
        print('open')
    else:
        print('ok')

if __name__ == '__main__':
    solve()
