"""Made-up credentials, one per shape in orbis.secret_shapes.

They are assembled at runtime, so no file in the repository contains a key-shaped string (the repository's
own secret scan, and GitHub's push protection, would rightly object).
"""

from __future__ import annotations

FAKE_KEYS = {
    "an Anthropic API key": "sk-" + "ant-" + "api03-" + "A1b2" * 10,
    "an OpenAI API key": "sk-" + "proj-" + "Z9y8" * 10,
    "a GitHub token": "gh" + "p_" + "aB3d" * 9,
    "a GitHub fine-grained token": "github" + "_pat_" + "11AB" * 12,
    "a GitLab token": "gl" + "pat-" + "xY7z" * 6,
    "a Slack token": "xo" + "xb-" + "1234-5678-abcd",
    "a Stripe secret key": "sk" + "_live_" + "Qw3r" * 6,
    "a Hugging Face token": "h" + "f_" + "AbCd" * 9,
    "an AWS access key ID": "AK" + "IA" + "ABCDEFGH12345678",
    "a Google API key": "AI" + "za" + "Sy" + "B1c2" * 8 + "d3e",
    "a JSON Web Token": "ey" + "JhbGciOiJIUzI1NiJ9." + "ey" + "JzdWIiOiIxMjM0NTY3ODkwIn0." + "abcDEF123456",
    "a private key": "-----BEGIN "
    + "RSA PRIVATE"
    + " KEY-----\nMIIBOgIBAAJBAKj34GkxFhD90vcNLYLInFEX\n-----END "
    + "RSA PRIVATE"
    + " KEY-----",
}
