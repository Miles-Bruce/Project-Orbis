#!/usr/bin/env python3
import sys

def main():
    line = sys.stdin.readline()
    if not line or line == '\n':
        return
    
    # Remove trailing newline
    line = line.rstrip('\n')
    
    # First, identify brackets to process (exclude those in quoted sections)
    # Consecutive double quotes act as a delimiter - ignore everything between them
    processed = []  # list of (char, position) tuples
    
    i = 0
    n = len(line)
    
    while i < n:
        if line[i] == '"':
            # Found opening quote - find closing quote
            j = i + 1
            while j < n and line[j] != '"':
                j += 1
            
            if j >= n:
                # No closing quote on this line - treat as unmatched, don't skip
                pass
            else:
                # Found closing quote at position j (0-indexed)
                # Everything from i to j is the quoted region
                # Skip all brackets in this region
                k = i + 1
                while k <= j:
                    if line[k] in '()[]{}':
                        pass  # skip bracket
                    else:
                        processed.append((line[k], k + 1))  # save other characters with position
                    
                    k += 1
                continue
        
        # Not a quote, just add the character (or its position if it's a bracket)
        if line[i] in '()[]{}':
            processed.append((line[i], i + 1))
        else:
            processed.append((line[i], i + 1))
        
        i += 1
    
    # Now validate brackets using stack with positions
    stack = []  # stores opening bracket positions (0-indexed)
    
    for pos, char in enumerate(processed):
        char_val = processed[pos][0]
        
        if char_val in '([{':
            # Opening bracket - track its position (0-indexed internally)
            actual_pos = processed[pos][1]  # this is 1-indexed from original line
            stack.append(actual_pos)
        elif char_val == ')':
            if not stack or stack[-1] != pos:
                # Mismatched closing bracket - print position and exit
                print(pos + 1)  # convert back to 1-indexed
                return
            stack.pop()
        elif char_val == ']':
            if not stack or stack[-1] != pos:
                # Mismatched closing bracket
                print(pos + 1)
                return
            stack.pop()
        elif char_val == '}':
            if not stack or stack[-1] != pos:
                # Mismatched closing bracket
                print(pos + 1)
                return
            stack.pop()
    
    # After processing all characters, check for unclosed brackets
    if stack:
        print("open")
    else:
        print("ok")

if __name__ == "__main__":
    main()
