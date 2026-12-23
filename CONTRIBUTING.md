# Contributing

Corrections matter most. If a figure looks wrong, open an issue with the panel
name, what it shows, and a link to the publisher's own figure.

## Reporting a bug or suggesting a change

Open a GitHub issue. If you would rather not use GitHub, email
contact@eudataproject.com. Security problems go to [SECURITY.md](SECURITY.md)
instead, not to a public issue.

English is the working language for issues, code comments and documentation.

## Sending a change

1. Fork the repository and make a branch.
2. Install the tools: `pip install -r requirements-dev.txt`
3. Run `ruff check .` and `pytest`. Both must pass.
4. Open a pull request saying what changed and why.

New functionality needs a test in `tests/`. A bug fix should come with a test
that fails without the fix, where that is practical.

## House rules

- Every figure comes from a named publisher. Nothing is estimated or modelled.
- Every panel needs `measures` and `caveat` text; a test enforces this.
- Hand-entered rows need a source link.
- Never commit `.env`, keys, tokens or passwords.
