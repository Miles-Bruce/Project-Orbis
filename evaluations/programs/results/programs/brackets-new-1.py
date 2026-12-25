#!/usr/bin/env python3
import sys

def main():
    line = sys.stdin.readline()
    
    # Count quotes to know if we're inside them
    in_quotes = False
    
    stack = []
    position = 1  # 1-indexed
    
    for i, ch in enumerate(line):
        pos = i + 1
        
        # Handle double quotes
        if ch == '"':
            in_quotes = not in_quotes
            continue
        
        # Ignore brackets inside quotes
        if in_quotes:
            continue
        
        # Process brackets
        if ch in '([{':
            stack.append(ch)
        elif ch in ')]}':
            if not stack:
                # No matching opening bracket
                print(pos)
                return
            
            expected = {'(': ')', '[': ']', '{': '}'}[stack.pop()]
            if ch != expected:
                # Mismatch
                print(pos)
                return
    
    if stack:
        print("open")
    else:
        print("ok")

if __name__ == "__main__":
    main()
