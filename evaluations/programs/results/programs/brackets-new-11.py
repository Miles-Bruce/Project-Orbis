#!/usr/bin/env python3
import sys

def main():
    input_str = sys.stdin.readline()
    
    stack = []  # Will store opening bracket characters as strings
    
    in_quotes = False
    
    for i, ch in enumerate(input_str):
        pos = i + 1  # 1-indexed position
        
        # Check for double quotes to toggle quote state
        if ch == '"':
            in_quotes = not in_quotes
            continue
        
        # Skip if inside quotes
        if in_quotes:
            continue
        
        # Handle brackets
        if ch == '(':
            stack.append(ch)
        elif ch == ')':
            if not stack or stack[-1] != '(':
                print(pos)
                return
            stack.pop()
        elif ch == '[':
            stack.append(ch)
        elif ch == ']':
            if not stack or stack[-1] != '[':
                print(pos)
                return
            stack.pop()
        elif ch == '{':
            stack.append(ch)
        elif ch == '}':
            if not stack or stack[-1] != '{':
                print(pos)
                return
            stack.pop()
    
    # After processing all characters
    if not stack:
        print("ok")
    else:
        print("open")

if __name__ == "__main__":
    main()
