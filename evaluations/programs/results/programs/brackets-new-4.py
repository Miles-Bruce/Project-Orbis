#!/usr/bin/env python3
import sys

def main():
    line = sys.stdin.readline().rstrip('\n')
    
    stack = []
    
    for i, ch in enumerate(line):
        pos = i + 1  # 1-indexed position
        
        if ch == '"':
            # Toggle quote state - but actually the requirement is to ignore brackets BETWEEN quotes
            # So we need a way to track if we're inside any ""
            pass
        
        # Check for opening brackets (not in quotes)
        if ch in '([{':
            stack.append(ch)
        
        # Check for closing brackets (not in quotes)
        elif ch in ')]}':
            if not stack:
                print(pos)
                return
            
            expected = {')': '[', ']': '(', '}': '('}.get(ch, None)
            # Wait that's wrong too. Let me use the correct mapping.
            