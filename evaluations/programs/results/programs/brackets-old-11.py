import sys

def main():
    line = sys.stdin.read()
    
    in_quotes = False
    stack = []
    
    for i, char in enumerate(line):
        if char == '"':
            in_quotes = not in_quotes
            continue
        
        if not in_quotes:
            if char in '([{':
                stack.append((char, i + 1))
            elif char in ')]}':
                if len(stack) == 0:
                    print(i + 1)
                    return
                
                open_char = stack[-1][0]
                if not ((open_char == '(' and char == ')') or
                        (open_char == '[' and char == ']') or
                        (open_char == '{' and char == '}')):
                    print(i + 1)
                    return
    
    if len(stack) > 0:
        print("open")
    else:
        print("ok")

if __name__ == "__main__":
    main()
