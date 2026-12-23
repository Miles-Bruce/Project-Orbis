# Let another program hand ORBIS a task (A2A)

`orbis a2a serve` answers programs **on this computer only**, and only those with a token you gave them. It is
off unless you write an `a2a_server` section in a policy and start it. See
[the plan](../../docs/milestone-6.md) for what a caller can never reach.

Offline and free, with a scripted model. In PowerShell, from this folder:

```powershell
$env:ORBIS_A2A_EXAMPLE_TOKEN = python -c "import secrets; print(secrets.token_urlsafe(32))"
```

```powershell
Start-Process orbis -ArgumentList "a2a serve --policy policy.yaml --script ../hello-file/script.yaml"
```

```powershell
python client.py 127.0.0.1:8650 task.json
```

The client is a program of its own that uses nothing from ORBIS. It prints the agent it found,
`TASK_STATE_COMPLETED`, and the file the agent wrote. Close the server's window, or press Ctrl+C in it, to stop.

- **"Completed" means the caller's own checks passed.** The caller writes the checks.
- Every run is in your run history: `orbis trace <run>` names the caller.
