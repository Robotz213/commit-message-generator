"""Gerador de commit messages usando Git e Ollama com split de diff."""

from __future__ import annotations

import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Annotated
from zoneinfo import ZoneInfo

import typer
from git import Repo
from git.exc import (
    GitCommandError,
    InvalidGitRepositoryError,
    NoSuchPathError,
)
from gitdb.exc import BadName
from ollama import Client

if TYPE_CHECKING:
    from collections.abc import Iterable

COMMIT_MESSAGE_INSTRUCTIONS_PATH = Path(
    ".github/copilot-commit-message-instructions.md"
)
COMMIT_CONTEXT_DIR = Path.home() / "ollama" / "commit-messages"
COMMIT_HISTORY_LIMIT = 5
# MODEL_NAME = "qwen3.5:latest"  # noqa: ERA001
MODEL_NAME = "qwen3.5:0.8b"
GIT_ERRORS = (
    GitCommandError,
    InvalidGitRepositoryError,
    NoSuchPathError,
    BadName,
)
app = typer.Typer(
    add_completion=False,
    help="Gera mensagens de commit a partir do diff Git usando Ollama.",
)


def write_stdout(message: str, *, end: str = "\n") -> None:
    """Escreve no stdout."""
    sys.stdout.write(f"{message}{end}")


def write_stderr(message: str, *, end: str = "\n") -> None:
    """Escreve no stderr."""
    sys.stderr.write(f"{message}{end}")


def get_diff_path(item: object) -> str:
    """Retorna o caminho disponível em um objeto Diff."""
    return str(
        getattr(item, "b_path", None) or getattr(item, "a_path", "")
    )


def get_diff_paths(items: Iterable[object]) -> list[str]:
    """Retorna caminhos existentes em uma sequência de objetos Diff."""
    changed = []
    for item in items:
        path = get_diff_path(item)
        if path:
            changed.append(path)
    return changed


def get_commit_message_instructions(repo_path: Path) -> str:
    """Retorna as instruções oficiais para mensagens de commit."""
    instructions_path = repo_path / COMMIT_MESSAGE_INSTRUCTIONS_PATH
    try:
        instructions = instructions_path.read_text(
            encoding="utf-8"
        ).strip()
    except OSError as error:
        write_stderr(f"Erro ao ler instruções de commit: {error}")
        return ""
    else:
        return instructions


def get_git_diff(repo_path: Path) -> str:
    """Retorna o diff dos arquivos staged para commit."""
    try:
        repo = Repo(repo_path)
        diff_text = repo.git.diff("--cached")

        if not diff_text:
            # Se não há staged, pega as mudanças do working directory
            diff_text = repo.git.diff()

    except GIT_ERRORS as error:
        write_stderr(f"Erro ao obter diff do Git: {error}")
        return ""
    else:
        return diff_text or ""


def get_changed_files(repo_path: Path) -> list[str]:
    """Retorna lista de arquivos modificados."""
    try:
        repo = Repo(repo_path)
    except GIT_ERRORS as error:
        write_stderr(f"Erro ao obter arquivos modificados: {error}")
        return []

    try:
        changed = get_diff_paths(repo.index.diff("HEAD"))
    except BadName:
        changed = []

    if not changed:
        changed = get_diff_paths(repo.index.diff(None))

    return changed


def get_previous_commit_messages(
    repo_path: Path,
    limit: int = COMMIT_HISTORY_LIMIT,
) -> str:
    """Retorna as mensagens dos commits anteriores."""
    try:
        repo = Repo(repo_path)
        history = repo.git.log(
            f"-{limit}",
            "--pretty=format:%h %s",
        )
    except GIT_ERRORS as error:
        write_stderr(f"Erro ao obter histórico de commits: {error}")
        return ""
    else:
        return history.strip()


def save_commit_context(
    *,
    context_dir: Path,
    instructions: str,
    previous_commits: str,
    files: list[str],
    diff: str,
    chunk_messages: list[str],
    final_message: str,
) -> Path:
    """Salva o contexto usado para gerar a mensagem de commit."""
    context_dir.mkdir(parents=True, exist_ok=True)

    timestamp = datetime.now(tz=UTC).strftime("%Y%m%d-%H%M%S")
    context_file = context_dir / f"{timestamp}-commit-context.md"
    files_text = "\n".join(f"- {file}" for file in files)
    chunk_messages_text = "\n\n---\n\n".join(chunk_messages)

    content = f"""# Contexto de commit

Gerado em: {timestamp} UTC

## Mensagem final

```text
{final_message}
```

## Arquivos alterados

{files_text}

## Instruções

```markdown
{instructions}
```

## Commits anteriores

```text
{previous_commits}
```

## Mensagens intermediárias

```text
{chunk_messages_text}
```

## Diff

```diff
{diff}
```
"""

    context_file.write_text(content, encoding="utf-8")
    return context_file


def build_current_change_context(files: list[str], diff: str) -> str:
    """Monta um resumo objetivo da mudança atual."""
    files_text = "\n".join(f"- {file}" for file in files)
    added_symbols = []
    for line in diff.splitlines():
        if line.startswith(("+def ", "+class ")):
            added_symbols.append(line[1:].strip())
        if line.startswith("+") and line[1:].isupper():
            added_symbols.append(line[1:].strip())

    symbols_text = "\n".join(f"- {symbol}" for symbol in added_symbols)
    if not symbols_text:
        symbols_text = "- Nenhum símbolo novo identificado."

    return f"""Arquivos reais alterados:
{files_text}

Símbolos adicionados no diff atual:
{symbols_text}
"""


def is_valid_commit_message(message: str, files: list[str]) -> bool:
    """Valida se a mensagem segue o contrato mínimo esperado."""
    if "Arquivos Alterados:" not in message:
        return False

    return all(file in message for file in files)


def build_fallback_commit_message(files: list[str], diff: str) -> str:
    """Cria uma mensagem conservadora quando o modelo falha."""
    if (
        "save_commit_context" in diff
        or "get_previous_commit_messages" in diff
    ):
        detail = (
            "Atualiza o gerador para usar histórico recente "
            "como referência de formato e salvar o contexto da geração."
        )
        file_detail = (
            "adiciona leitura de commits anteriores, persistência do "
            "contexto em Markdown e validação básica da resposta gerada"
        )
    else:
        detail = (
            "Atualiza o código conforme o diff atual, mantendo "
            "a mensagem "
            "limitada aos arquivos realmente alterados."
        )
        file_detail = (
            "registra as alterações do diff atual sem reutilizar "
            "contexto de commits anteriores"
        )

    files_text = "\n".join(
        f"    - {file}: {file_detail}" for file in files
    )
    return f"""🔧 refact: ajusta gerador
    {detail}

Arquivos Alterados:
{files_text}"""


def chat_commit_message(prompt: str, *, model_name: str) -> str:
    """Chama o Ollama e retorna a resposta completa."""
    client = Client()
    messages = [
        {
            "role": "system",
            "content": (
                "Você gera apenas mensagens de commit em português. "
                "Use apenas o diff atual como fonte de verdade. "
                "Nunca invente arquivos, mudanças ou contexto externo."
            ),
        },
        {
            "role": "user",
            "content": prompt,
        },
    ]

    commit_msg = ""
    for part in client.chat(
        model_name,
        messages=messages,
        stream=True,
        think=False,
    ):
        commit_msg += part["message"]["content"]

    return commit_msg.strip()


def split_diff_into_chunks(
    diff: str, chunk_size: int = 8000
) -> list[str]:
    """Divide o diff em chunks para evitar erro de response too long."""
    if not diff:
        return []

    chunks = []
    current_chunk = ""

    for line in diff.split("\n"):
        if len(current_chunk) + len(line) > chunk_size:
            if current_chunk:
                chunks.append(current_chunk.strip())
            current_chunk = line + "\n"
        else:
            current_chunk += line + "\n"

    if current_chunk.strip():
        chunks.append(current_chunk.strip())

    return chunks


def generate_commit_message_for_chunk(
    diff_chunk: str,
    files: list[str],
    instructions: str,
    previous_commits: str,
    chunk_num: int,
    total_chunks: int,
    model_name: str,
) -> str:
    """Gera commit message para um chunk do diff usando Ollama."""
    files_str = "\n".join(f"  - {f}" for f in files)
    chunk_info = (
        f" (parte {chunk_num}/{total_chunks})"
        if total_chunks > 1
        else ""
    )
    current_context = build_current_change_context(files, diff_chunk)

    prompt = (
        "Analise as seguintes mudanças de código"
        f"{chunk_info} e gere uma mensagem de commit seguindo "
        "exatamente as instruções abaixo.\n"
        f"""

Instruções obrigatórias:
{instructions}

Resumo objetivo da mudança atual:
{current_context}

Mensagens recentes apenas para referência de estilo:
{previous_commits}

Arquivos modificados nesta mudança atual:
{files_str}

Diff da mudança atual, que é a única fonte de verdade:
{diff_chunk}

Regras adicionais:
- Descreva somente o que aparece no diff da mudança atual.
- Não copie assunto, arquivos ou detalhes dos commits anteriores.
- Preserve o formato indicado nas instruções obrigatórias.
- Não use blocos de código markdown na resposta.
- Não ultrapasse 25 caracteres no sumário breve.
- Inclua todos os arquivos modificados na seção "Arquivos Alterados".
- Use os commits anteriores apenas para imitar o formato.
- Mantenha continuidade de estilo com o histórico.

Responda APENAS com a mensagem de commit, sem explicações adicionais."""
    )

    write_stderr(
        "Gerando commit message "
        f"(parte {chunk_num}/{total_chunks})...\n"
    )
    return chat_commit_message(prompt, model_name=model_name)


def consolidate_messages(
    messages: list[str],
    instructions: str,
    previous_commits: str,
    model_name: str,
) -> str:
    """Consolida múltiplas commit messages em uma só."""
    if len(messages) == 1:
        return messages[0]

    messages_text = "\n---\n".join(messages)
    prompt = (
        "Você recebeu múltiplas versões de commit messages para "
        "o mesmo "
        "conjunto de mudanças.\n"
        "Consolide-as em uma única mensagem de commit seguindo "
        "exatamente "
        "as instruções abaixo.\n"
        f"""

Instruções obrigatórias:
{instructions}

Mensagens recentes apenas para referência de estilo:
{previous_commits}

Versões recebidas:
{messages_text}

Regras adicionais:
- Descreva somente a mudança atual representada nas versões recebidas.
- Não copie assunto, arquivos ou detalhes dos commits anteriores.
- Preserve o formato indicado nas instruções obrigatórias.
- Não use blocos de código markdown na resposta.
- Não ultrapasse 25 caracteres no sumário breve.
- Inclua todos os arquivos modificados na seção "Arquivos Alterados".
- Una pontos repetidos e mantenha descrições objetivas.
- Use os commits anteriores apenas para imitar o formato.
- Mantenha continuidade de estilo com o histórico.

Responda APENAS com a mensagem de commit consolidada."""
    )

    write_stderr("Consolidando commit messages...\n")
    return chat_commit_message(prompt, model_name=model_name)


@app.command()
def main(
    repo_path: Annotated[
        Path | None,
        typer.Option(
            "--repo",
            "-r",
            exists=True,
            file_okay=False,
            dir_okay=True,
            readable=True,
            resolve_path=True,
            help="Repositório Git que será analisado.",
        ),
    ] = None,
    model_name: Annotated[
        str,
        typer.Option(
            "--model",
            "-m",
            help="Modelo Ollama usado para gerar a mensagem.",
        ),
    ] = MODEL_NAME,
    chunk_size: Annotated[
        int,
        typer.Option(
            "--chunk-size",
            min=1000,
            help="Tamanho máximo de cada parte do diff.",
        ),
    ] = 8000,
    history_limit: Annotated[
        int,
        typer.Option(
            "--history-limit",
            min=0,
            help="Quantidade de commits recentes usados como estilo.",
        ),
    ] = COMMIT_HISTORY_LIMIT,
    context_dir: Annotated[
        Path,
        typer.Option(
            "--context-dir",
            file_okay=False,
            dir_okay=True,
            writable=True,
            resolve_path=True,
            help="Diretório onde o contexto da geração será salvo.",
        ),
    ] = COMMIT_CONTEXT_DIR,
    output_dir: Annotated[
        Path | None,
        typer.Option(
            "--output-dir",
            file_okay=False,
            dir_okay=True,
            writable=True,
            resolve_path=True,
            help="Diretório onde a mensagem final será gravada.",
        ),
    ] = None,
    save_output: Annotated[
        bool,
        typer.Option(
            "--save-output/--no-save-output",
            help="Grava a mensagem final em arquivo.",
        ),
    ] = True,
) -> None:
    """Gera uma mensagem de commit para o diff atual."""
    selected_repo_path = repo_path or Path.cwd()

    instructions = get_commit_message_instructions(selected_repo_path)
    if not instructions:
        write_stderr("Instruções de commit não encontradas.")
        raise typer.Exit(1)

    # Obtém mudanças do Git
    diff = get_git_diff(selected_repo_path)
    files = get_changed_files(selected_repo_path)
    previous_commits = get_previous_commit_messages(
        selected_repo_path, limit=history_limit
    )

    if not diff and not files:
        write_stderr("Nenhuma mudança detectada.")
        raise typer.Exit(1)

    # Divide o diff em chunks
    chunks = split_diff_into_chunks(diff, chunk_size=chunk_size)

    if not chunks:
        write_stderr("Nenhum diff para processar.")
        raise typer.Exit(1)

    write_stderr(f"Processando {len(chunks)} chunk(s) de diff...\n")

    # Gera commit message para cada chunk
    commit_messages = []
    for i, chunk in enumerate(chunks, 1):
        msg = generate_commit_message_for_chunk(
            chunk,
            files,
            instructions,
            previous_commits,
            i,
            len(chunks),
            model_name,
        )
        if msg:
            commit_messages.append(msg)

    if not commit_messages:
        write_stderr("Erro ao gerar commit messages.")
        raise typer.Exit(1)

    # Consolida as mensagens se houver múltiplas
    final_message = consolidate_messages(
        commit_messages, instructions, previous_commits, model_name
    )
    if not is_valid_commit_message(final_message, files):
        write_stderr(
            "Mensagem fora do contrato; nova tentativa sem histórico."
        )
        final_message = generate_commit_message_for_chunk(
            diff,
            files,
            instructions,
            "",
            1,
            1,
            model_name,
        )

    if not is_valid_commit_message(final_message, files):
        write_stderr(
            "Mensagem ainda inválida; usando fallback baseado no diff."
        )
        final_message = build_fallback_commit_message(files, diff)

    context_file = save_commit_context(
        context_dir=context_dir,
        instructions=instructions,
        previous_commits=previous_commits,
        files=files,
        diff=diff,
        chunk_messages=commit_messages,
        final_message=final_message,
    )

    write_stdout("\n" + "=" * 72)
    write_stdout("Commit message final:")
    write_stdout("=" * 72)
    write_stdout(final_message)

    now_ = datetime.now(ZoneInfo("America/Manaus")).isoformat()

    if save_output:
        file = f"commit-message-{now_}"
        messages = output_dir or selected_repo_path.joinpath(
            "commit-messages"
        )
        messages.mkdir(exist_ok=True, parents=True)
        messages.joinpath(file).write_text(
            final_message, encoding="utf-8"
        )

    write_stderr(f"Contexto salvo em: {context_file}")


if __name__ == "__main__":
    main()
