import sys

def main():
    line = sys.stdin.readline()
    
    stack = []  # Stack of opening bracket characters
    bracket_map = {')': '(', ']': '[', '}': '{'}
    closing_brackets = set(bracket_map.keys())
    
    result_idx = 1  # Position counter (1-indexed)
    
    i = 0
    n = len(line)
    
    while i < n:
        char = line[i]
        
        if char == '"':
            i += 1
            continue
        
        result_idx += 1
        
        if char in "([{":
            stack.append(char)
        elif char in closing_brackets:
            matching_open = bracket_map[char]
            
            if len(stack) == 0:
                print(result_idx)
                return
            
            expected_open = stack[-1]
            if expected_open != matching_open:
                print(result_idx)
                return
            
            stack.pop()
        
        i += 1
    
    if len(stack) == 0:
        print("ok")
    else:
        print("open")

if __name__ == "__main__":
    main()
