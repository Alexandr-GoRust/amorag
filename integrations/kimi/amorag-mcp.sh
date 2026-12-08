#!/bin/bash
# Обёртка MCP-сервера AMORAG для Kimi.
#
# Kimi передаёт запускаемому серверу прокси-переменные окружения, и в no_proxy
# оказывается «[::1]». Библиотека httpx не может разобрать такое значение, и
# сервер падает при старте до первого ответа:
#   httpx.InvalidURL: Invalid port: ':1]'
# Сервер обращается к Qdrant и Ollama на этом же компьютере напрямую, минуя
# прокси, поэтому обёртка просто снимает прокси-переменные. Если ваши Qdrant
# или Ollama доступны только через прокси — эту обёртку применять нельзя.
#
# Установка:
#   mkdir -p ~/.local/share/amorag
#   cp integrations/kimi/amorag-mcp.sh ~/.local/share/amorag/
#   chmod +x ~/.local/share/amorag/amorag-mcp.sh
# и укажите обёртку в конфиге — config.example.json рядом.

unset PYTHONPATH http_proxy https_proxy HTTP_PROXY HTTPS_PROXY all_proxy ALL_PROXY no_proxy NO_PROXY
export AMORAG_AGENT="${AMORAG_AGENT:-kimi}"

exec "$HOME/.local/share/amorag/venv/bin/amorag-mcp" "$@"
