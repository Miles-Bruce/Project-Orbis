import sys

def main():
    line = sys.stdin.readline()
    
    in_quote = False
    
    stack = []  # Each element is (char, position)
    
    i = 0
    while i < len(line):
        char = line[i]
        
        if char == '"':
            in_quote = not in_quote
        
        if not in_quote and ((char == '(') or (char == ')') or 
                            (char == '[') or (char == ']') or 
                            (char == '{') or (char == '}')):
            
            # Position is 1-indexed
            pos = i + 1
            
            if char in '({[':
                stack.append((char, pos))
            elif char in ')}]':
                if not stack:
                    print(pos)
                    return
                
                opening = stack[-1][0]
                closing_pairs = {')': '(', ']': '[', '}': '{'}
                expected = closing_pairs[char]
                
                if opening != expected:
                    print(pos)
                    return
                
                stack.pop()
        
        i += 1
    
    # After processing all brackets
    if not stack:
        print("ok")
    else:
        print("open")

if __name__ == "__main__":
    main()
