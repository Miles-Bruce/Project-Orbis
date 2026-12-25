import sys

def main():
    line = sys.stdin.readline().rstrip('\n')
    
    stack = []  # Stack of opening bracket characters
    in_quotes = False
    
    for i, char in enumerate(line):
        pos = i + 1  # 1-indexed
        
        if char == '"':
            in_quotes = not in_quotes
            continue
        
        if in_quotes:
            continue
        
        if char == '(':
            stack.append('(')
        elif char == '[':
            stack.append('[')
        elif char == '{':
            stack.append('{')
        elif char == ')':
            if not stack or stack[-1] != '(':
                print(pos)
                return
            else:
                stack.pop()
        elif char == ']':
            if not stack or stack[-1] != '[':
                print(pos)
                return
            else:
                stack.pop()
        elif char == '}':
            if not stack or stack[-1] != '{':
                print(pos)
                return
            else:
                stack.pop()
    
    if stack:
        print("open")
    else:
        print("ok")

if __name__ == "__main__":
    main()
