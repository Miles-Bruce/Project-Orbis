import sys

def check_brackets(line):
    in_quotes = False
    stack = []
    
    for pos, char in enumerate(line, 1):
        if char == '"':
            in_quotes = not in_quotes
            continue
        
        if in_quotes:
            continue
        
        if char in '([{':
            stack.append(char)
        elif char in ')]}':
            if not stack:
                return pos
            opening = stack.pop()
            pairs = {')': '(', ']': '[', '}': '{'}
            if opening != pairs[char]:
                return pos
    
    if stack:
        return "open"
    
    return "ok"

def main():
    line = sys.stdin.readline().strip()
    result = check_brackets(line)
    print(result)

if __name__ == "__main__":
    main()
