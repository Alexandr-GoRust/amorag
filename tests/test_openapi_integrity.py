"""OpenAPI: структурные гарантии (corrective по аудиту B1ED725).

1. YAML без дублирующихся ключей: yaml.safe_load молча перезаписывает
   дубликаты (в b1ed725 это скрыло дубль `AddFactResponse.id`) — проверяем
   кастомным загрузчиком, который падает на первом дубликате на любом
   уровне вложенности.
2. openapi-spec-validator: спецификация остаётся валидной.
"""

from __future__ import annotations

from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
SPEC = REPO / "docs/openapi.yaml"


class _DuplicateKeyError(Exception):
    pass


class _UniqueKeyLoader(__import__("yaml").SafeLoader):
    """SafeLoader, падающий на дублирующемся ключе в любом mapping."""

    def construct_mapping(self, node, deep=False):
        seen = set()
        for key_node, _ in node.value:
            key = self.construct_object(key_node, deep=deep)
            if key in seen:
                raise _DuplicateKeyError(
                    f"дублирующийся ключ {key!r} (строка {key_node.start_mark.line + 1})"
                )
            seen.add(key)
        return super().construct_mapping(node, deep=deep)


def _load_unique():
    import yaml

    with SPEC.open(encoding="utf-8") as fh:
        return yaml.load(fh, Loader=_UniqueKeyLoader)


def test_openapi_has_no_duplicate_keys():
    import yaml

    _load_unique()  # дубликат → _DuplicateKeyError


def test_openapi_is_valid_spec():
    yaml = pytest.importorskip("yaml")
    spec = _load_unique()
    validator = pytest.importorskip("openapi_spec_validator")
    validator.validate(spec)
    assert spec["openapi"].startswith("3.")
    assert spec["info"]["version"]


def test_no_duplicate_keys_in_any_repo_yaml():
    """Все yaml-файлы репо без дублирующихся ключей (док-схемы врут молча иначе)."""
    import yaml

    # .gitlab-ci.yml исключён: использует YAML merge-ключи (<<), которые
    # custom loader не flattening'ит — дубли ключей там проверяет валидатор CI
    candidates = [SPEC]
    candidates += sorted((REPO / "docs").glob("*.yaml"))
    candidates += sorted((REPO / "integrations").rglob("*.yaml"))
    candidates += sorted((REPO / "integrations").rglob("*.yml"))
    checked = 0
    for path in candidates:
        if not path.exists():
            continue
        try:
            with path.open(encoding="utf-8") as fh:
                yaml.load(fh, Loader=_UniqueKeyLoader)
            checked += 1
        except _DuplicateKeyError as e:
            pytest.fail(f"{path.name}: {e}")
    assert checked >= 2
