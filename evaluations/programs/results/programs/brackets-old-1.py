#!/usr/bin/env python3
import sys

def main():
    line = sys.stdin.readline().rstrip('\n')
    
    stack = []  # Will store (bracket_char, position) tuples
    i = 0
    n = len(line)
    in_quotes = False
    
    while i < n:
        char = line[i]
        
        if char == '"':
            in_quotes = not in_quotes
            i += 1
            continue
        
        if in_quotes:
            i += 1
            continue
        
        if char in '([{':
            stack.append((char, i + 1))
            i += 1
        elif char in ')]}':
            if not stack:
                print(i + 1)
                return
            
            top_char = stack[-1][0]
            
            if (top_char == '(' and char != ')') or \
               (top_char == '[' and char != ']') or \
               (top_char == '{' and char != '}'):
                print(i + 1)
                return
            
            stack.pop()
            i += 1
    
    if not stack:
        print("ok")
    else:
        print("open")

if __name__ == "__main__":
    main()
