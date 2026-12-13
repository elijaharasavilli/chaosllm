# chaosllm (npx wrapper)

Chaos testing for LLM apps and AI agents, started with one command:

```bash
npx chaosllm run "node my-agent.js" --fail-under 80
```

This package is a thin launcher. The real tool is the Python package
[chaosllm](https://pypi.org/project/chaosllm/). The launcher finds Python for you and runs it,
so it works for apps written in any language: your app only needs to call an LLM API
(OpenAI, Claude, Gemini or Azure) using a base URL that ChaosLLM sets for it.

It looks for, in order: a Python that already has `chaosllm`, then `uvx`, then `pipx`.
If none is found it tells you what to install.

Full docs: https://github.com/elijaharasavilli/chaosllm
