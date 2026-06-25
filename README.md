# Commit Message Generator

CLI para gerar mensagens de commit em português a partir do diff atual
do Git, usando Ollama.

## Uso

Sincronize o ambiente:

```bash
uv sync
```

Execute pelo comando de shell:

```bash
uv run cmg
```

Ou use o nome completo:

```bash
uv run commit-message-generator
```

Também funciona como módulo Python:

```bash
uv run python -m commit_generator
```

Por padrão, o comando analisa o repositório do diretório atual, lê
`.github/copilot-commit-message-instructions.md`, usa o modelo
`qwen3.5:0.8b` do Ollama e salva:

- a mensagem final em `commit-messages/`;
- o contexto completo em `~/ollama/commit-messages/`.

## Opções úteis

```bash
uv run cmg --help
uv run cmg --repo /caminho/do/repo
uv run cmg --model qwen3.5:0.8b
uv run cmg --chunk-size 12000
uv run cmg --history-limit 3
uv run cmg --no-save-output
```
