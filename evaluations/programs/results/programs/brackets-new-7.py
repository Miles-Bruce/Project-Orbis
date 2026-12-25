import sys

def main():
    line = sys.stdin.readline()
    
    stack = []  # Stack of opening bracket characters and their types
    in_quotes = False
    
    for i, ch in enumerate(line):
        pos = i + 1
        
        if ch == '"':
            in_quotes = not in_quotes
            continue
        
        if ch in "([{":
            stack.append(ch)
        elif ch in ")]}":
            if in_quotes:
                continue
            
            if not stack:
                print(pos)
                return
            
            expected_close = {"(": ")", "[": "]", "{": "}"}.get(stack[-1])
            if ch != expected_close:
                print(pos)
                return
            
            stack.pop()
    
    if len(stack) > 0:
        print("open")
    else:
        print("ok")

if __name__ == "__main__":
    main()
