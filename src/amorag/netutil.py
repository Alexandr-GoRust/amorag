"""Настройки сетевых клиентов пакета (Qdrant, Ollama)."""
import ipaddress
from urllib.parse import urlparse


def _is_loopback_host(host: str) -> bool:
    """Имя узла — адрес этого же компьютера: localhost, ::1 или 127.0.0.0/8."""
    host = host.rstrip(".")  # «localhost.» — то же имя в полной записи
    if host == "localhost":
        return True
    try:
        # IPv4-адрес в записи IPv6 (::ffff:127.0.0.1) тоже признаётся локальным.
        return ipaddress.ip_address(host).is_loopback
    except ValueError:  # не адрес, а обычное имя узла сети
        return False


def is_loopback(url: str) -> bool:
    """Служба по адресу url — на этом же компьютере (127.0.0.0/8, localhost, ::1)."""
    # Схема может отсутствовать («127.0.0.1:6333») — добавляем, иначе узел
    # разбирается как схема. Разбор даёт имя узла в нижнем регистре.
    try:
        parsed = urlparse(url if "//" in url else "//" + url)
        host = parsed.hostname or ""
    except ValueError:  # битый адрес — не считаем локальным, ошибку покажет библиотека
        return False
    return _is_loopback_host(host)


def client_kwargs(url: str) -> dict:
    """Дополнительные аргументы конструктора HTTP-клиента для службы по адресу url.

    Для служб на этом же компьютере прокси не используются (trust_env=False).
    Библиотеки qdrant-client и ollama создают httpx-клиенты, которые берут прокси
    не только из переменных окружения, но и из системных настроек (macOS),
    причём системный список исключений при этом не учитывается. Запросы к
    локальным Qdrant и Ollama уходили в системный прокси и зависали до таймаута,
    как только прокси был выключен. Для внешних адресов поведение библиотек
    не меняется.
    """
    return {"trust_env": False} if is_loopback(url) else {}
