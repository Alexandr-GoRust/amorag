#!/usr/bin/env bash
# Пересборка стека AMORAG на новый релиз (Hook «после релиза»).
#
# Использование: bash scripts/rebuild_stack.sh <версия-без-v>
# Пример:        bash scripts/rebuild_stack.sh 0.7.0
#
# Что делает:
#   1. Проверяет, что тег vX.Y.Z существует и указывает на HEAD (или предка).
#   2. Пересобирает образы web и tg из текущего checkout.
#   3. Пересоздаёт контейнеры (qdrant/ollama не трогает — данные на volume).
#   4. Сверяет версию внутри web (/api/meta) с указанной — расхождение = FAIL.
#
# Запускать из корня репо на dev, синхронизированном с main после влития релиза.

set -euo pipefail

# docker/credential-helper могут отсутствовать в PATH неинтерактивной среды
if [ -d /usr/local/bin ] && ! echo "${PATH}" | grep -q "/usr/local/bin"; then
  export PATH="/usr/local/bin:${PATH}"
fi
DOCKER_BIN="$(command -v docker || true)"
[ -n "${DOCKER_BIN}" ] || { echo "✖ docker не найден в PATH"; exit 1; }

VERSION="${1:?Укажите версию без v, например: bash scripts/rebuild_stack.sh 0.7.0}"
TAG="v${VERSION}"

# 1) тег существует и достижим из HEAD
git rev-parse -q --verify "refs/tags/${TAG}" >/dev/null \
  || { echo "✖ тег ${TAG} не найден"; exit 1; }
git merge-base --is-ancestor "${TAG}" HEAD \
  || { echo "✖ тег ${TAG} не является предком HEAD — сначала синхронизируйте ветку с main"; exit 1; }
BRANCH=$(git branch --show-current)
echo "ветка: ${BRANCH}, релиз: ${TAG}"

# 2) пересборка образов web/tg
"${DOCKER_BIN}" compose build web tg

# 3) пересоздание контейнеров (qdrant/ollama не пересоздаются)
"${DOCKER_BIN}" compose up -d --no-deps web tg

# 4) сверка версии: ждём готовности web, читаем /api/meta
# с токеном — все запросы требуют X-Web-Token (берём из .env корня, не печатая)
PORT="${AMORAG_WEB_PORT:-6480}"
AUTH=()
if [ -f .env ] && grep -q '^AMORAG_WEB_TOKEN=..' .env; then
  TOKEN=$(grep '^AMORAG_WEB_TOKEN=' .env | cut -d= -f2-)
  AUTH=(-H "X-Web-Token: ${TOKEN}")
fi
for _ in $(seq 1 60); do
  META=$(curl -sS -m 5 "${AUTH[@]}" "http://127.0.0.1:${PORT}/api/meta" 2>/dev/null || true)
  echo "${META}" | grep -q '"version"' && break
  sleep 1
done
RUNNING=$(echo "${META}" | python3 -c "import json,sys; print(json.load(sys.stdin).get('version',''))" 2>/dev/null || true)
if [ "${RUNNING}" != "${VERSION}" ]; then
  echo "✖ РАСХОЖДЕНИЕ: в контейнере версия '${RUNNING}', ожидалась '${VERSION}'"
  exit 1
fi
echo "✓ стек на релизе ${TAG}: web version=${RUNNING}"

# tg: версия в контейнере
TG_VERSION=$("${DOCKER_BIN}" compose exec -T tg python -c "import amorag; print(amorag.__version__)" 2>/dev/null || echo "неизвестна")
if [ "${TG_VERSION}" != "${VERSION}" ]; then
  echo "✖ tg-контейнер на версии '${TG_VERSION}', ожидалась '${VERSION}'"
  exit 1
fi
echo "✓ tg на релизе ${TAG}"
echo "Готово: стек пересобран на ${TAG}."
