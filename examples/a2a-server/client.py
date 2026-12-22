"""A small A2A 1.0 client: finds the agent, sends one task, prints what came back.

It uses nothing from ORBIS, only Python's standard library: it plays the part of somebody else's program.

    python client.py 127.0.0.1:8650 task.json

The token is read from the environment variable ORBIS_A2A_EXAMPLE_TOKEN.
"""

import http.client
import json
import os
import sys
import uuid


def call(host, path, token, body=None):
    headers = {"Authorization": f"Bearer {token}", "A2A-Version": "1.0", "Content-Type": "application/json"}
    connection = http.client.HTTPConnection(host, timeout=120)
    connection.request("POST" if body else "GET", path, json.dumps(body) if body else None, headers)
    answer = connection.getresponse()
    data = json.load(answer)
    if answer.status != 200:
        sys.exit(f"refused ({answer.status}): {data['error']}")
    return data


def main():
    host, task_file = sys.argv[1], sys.argv[2]
    token = os.environ["ORBIS_A2A_EXAMPLE_TOKEN"]
    with open(task_file, encoding="utf-8") as f:
        task = json.load(f)

    card = call(host, "/.well-known/agent-card.json", token)
    skill = card["skills"][0]["id"]
    print(f"found {card['name']}, which offers: {skill}")

    url = card["supportedInterfaces"][0]["url"]
    if not url.startswith(f"http://{host}/"):
        sys.exit("the card names another address; the token is not sent there")

    message = {
        "messageId": str(uuid.uuid4()),
        "role": "ROLE_USER",
        "parts": [{"data": {"agent": skill, "task": task}}],
    }
    request = {"jsonrpc": "2.0", "id": 1, "method": "SendMessage", "params": {"message": message}}
    answer = call(host, url.removeprefix(f"http://{host}"), token, request)
    if "error" in answer:
        sys.exit(f"refused: {answer['error']['message']}")
    done = answer["result"]["task"]
    print(done["status"]["state"])
    for artifact in done.get("artifacts", []):
        print(f"--- {artifact['name']}\n{artifact['parts'][0]['text']}")


if __name__ == "__main__":
    main()
