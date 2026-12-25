#!/usr/bin/env python3
import sys

def main():
    line = sys.stdin.readline().strip()
    
    # Mapping for matching pairs and order
    matches = {')': '(', ']': '[', '}': '{'}
    opening_brackets = '({['
    closing_brackets = ')}]'
    
    stack = []  # Will store (char, position) tuples
    
    for i, char in enumerate(line):
        if char == '"':
            # Skip everything between double quotes
            continue
        
        pos = i + 1  # Positions are 1-indexed
        
        if char in opening_brackets:
            stack.append((char, pos))
        elif char in closing_brackets:
            if not stack:
                # No matching opening bracket - this is the first wrong closing bracket
                print(pos)
                return
            
            last_open = stack[-1]
            expected_open = matches[char]
            
            if last_open[0] != expected_open:
                # Mismatched brackets
                print(pos)
                return
    
    if not stack:
        print("ok")
    else:
        # Unclosed opening brackets remain - missing closing bracket at end
        print("open")

if __name__ == "__main__":
    main()
