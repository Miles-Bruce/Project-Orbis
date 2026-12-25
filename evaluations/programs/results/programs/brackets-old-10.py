#!/usr/bin/env python3
import sys

def main():
    line = sys.stdin.readline()
    
    # Remove trailing newline/whitespace
    line = line.rstrip('\r\n')
    
    stack = []  # Stack of opening bracket types
    in_quote = False
    
    # Map from bracket type to matching closing bracket type
    matches = {')': '(', ']': '[', '}': '{'}
    
    for i, char in enumerate(line):
        pos = i + 1  # 1-indexed position
        
        # Check if we're inside double quotes (ignore brackets between two " ")
        if char == '"':
            in_quote = not in_quote
            continue
        
        if in_quote:
            continue
            
        # Handle opening brackets
        if char in '([{':
            stack.append(char)
        
        # Handle closing brackets
        elif char in ')]}':
            expected_open = matches[char]
            
            if not stack:
                # No matching opening bracket
                print(pos)
                sys.exit()
            
            if stack[-1] != expected_open:
                # Mismatched bracket
                print(pos)
                sys.exit()
            
            stack.pop()
    
    # After processing all characters
    if not stack:
        print('ok')
    else:
        print('open')

if __name__ == '__main__':
    main()
