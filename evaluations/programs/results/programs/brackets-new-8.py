import sys

def check_brackets():
    line = sys.stdin.readline()
    
    # Find all positions of brackets that are inside double quotes
    ignore_positions = set()
    in_quote = False
    for i, char in enumerate(line):
        if char == '"':
            if not in_quote:
                in_quote = True
            else:
                in_quote = False
            continue
        elif (char in '([{)' and in_quote) or (char in ']})' and in_quote):
            ignore_positions.add(i)
    
    # Process the brackets using a stack, ignoring those inside quotes
    stack = []  # Store bracket type tuples
    
    for i, char in enumerate(line):
        if i in ignore_positions:
            continue
        
        # Use 1-indexed positions
        pos_1_indexed = i + 1
        
        if char in '([{':
            stack.append((char, pos_1_indexed))
        elif char in ']})':
            if not stack:
                # Closing bracket with no opening - always wrong
                print(pos_1_indexed)
                return
            
            top_char = stack[-1][0]
            expected_opening = {')': '(', ']': '[', '}': '{'}[char]
            
            if top_char != expected_opening:
                # Mismatch
                print(pos_1_indexed)
                return
            
            stack.pop()
    
    # After processing all brackets
    if not stack:
        print("ok")
    else:
        # Missing closing bracket at the end
        print("open")

if __name__ == "__main__":
    check_brackets()
