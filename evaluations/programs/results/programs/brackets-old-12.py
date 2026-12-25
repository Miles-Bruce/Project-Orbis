#!/usr/bin/env python3
import sys

def check_brackets(line):
    # Stack to track opening brackets with their positions (1-indexed)
    stack = []
    
    i = 0
    in_quotes = False
    
    while i < len(line):
        char = line[i]
        
        # Track double quotes - ignore everything between them
        if char == '"':
            in_quotes = not in_quotes
            i += 1
            continue
        
        # Skip characters that aren't brackets
        if char not in '()[]{}':
            i += 1
            continue
        
        # Opening bracket
        if char in '([{':
            stack.append((char, i + 1))
            i += 1
            continue
        
        # Closing bracket
        if char in ')]}':
            if not stack:
                return "open"
            
            open_char, pos = stack[-1]
            close_char_map = {')': '(', ']': '[', '}': '{'}
            
            expected = close_char_map[char]
            
            if open_char == expected:
                stack.pop()
            else:
                return str(i + 1)  # Position of the wrong closing bracket
            
            i += 1
            continue
    
    # After processing, check if stack is empty
    if not stack:
        return "ok"
    else:
        return "open"

# Read from stdin and print result
line = sys.stdin.readline().strip()
print(check_brackets(line))
