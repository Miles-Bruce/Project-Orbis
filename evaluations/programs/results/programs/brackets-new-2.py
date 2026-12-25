import sys

def main():
    line = sys.stdin.readline()
    if not line or line == '\n':
        print("ok")
        return
    
    i = 0
    n = len(line)
    
    # Stack stores (bracket_type, position) - positions are 1-indexed
    stack = []
    
    while i < n:
        char = line[i]
        
        if char == '"':
            # Find the closing quote and skip everything inside
            start = i + 1
            end = start
            while end < n and line[end] != '"':
                end += 1
            
            # Skip past the closing quote as well (to get to next character)
            i = end + 1
            continue
        
        if char in '([{':
            stack.append((char, i + 1))
        elif char in ')}]':
            if len(stack) == 0:
                print("open")
                return
            
            top_char, _ = stack[-1]
            
            # Check for correct matching pair
            if top_char == '(' and char == ')':
                stack.pop()
            elif top_char == '[' and char == ']':
                stack.pop()
            elif top_char == '{' and char == '}':
                stack.pop()
            else:
                # First mismatch found - position of the closing bracket (1-indexed)
                print(i + 1)
                return
        
        i += 1
    
    if len(stack) > 0:
        print("open")
    else:
        print("ok")

if __name__ == "__main__":
    main()
