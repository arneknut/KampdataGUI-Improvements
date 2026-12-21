"""Configuration persistence and normalization helpers for BandyTools.

This module deliberately has no NiceGUI dependency. Application-specific defaults,
paths and notification callbacks are supplied by the caller.
"""
import json
import os
import tempfile
from pathlib import Path


def migrate_tournaments(stored: dict, legacy_keys, defaults: dict) -> dict:
    config = dict(stored)
    old_keys = [f'{key}_{part}' for key in legacy_keys for part in ('ID', 'NAME')]
    if 'TOURNAMENTS' not in config and any(k in config for k in old_keys):
        config['TOURNAMENTS'] = [
            {part: str(config.get(f'{key}_{part.upper()}', default[part]) or '').strip()
             for part in ('name', 'id')}
            for key, default in zip(legacy_keys, defaults['TOURNAMENTS'])]
    for key in old_keys:
        config.pop(key, None)
    return config


def load_config(path: Path, defaults: dict, legacy_keys, notify=None) -> dict:
    config = dict(defaults)
    try:
        with open(path, 'r', encoding='utf-8') as stream:
            config.update(migrate_tournaments(json.load(stream), legacy_keys, defaults))
        old_duration = str(config.get('DURATION', '')).strip()
        if old_duration.isdigit() and int(old_duration) >= 1000:
            config['DURATION'] = str(int(old_duration) // 1000)
        if notify:
            notify('Config-file read at startup', type='info')
    except FileNotFoundError:
        if notify:
            notify('No config file found, using defaults', type='warning')
    except json.JSONDecodeError as exc:
        if notify:
            notify(f'config.json is invalid ({exc}), using defaults', type='negative')
    return config


def api_config(path: Path, defaults: dict, legacy_keys) -> dict:
    config = dict(defaults)
    try:
        with open(path, 'r', encoding='utf-8') as stream:
            config.update(migrate_tournaments(json.load(stream), legacy_keys, defaults))
    except (OSError, json.JSONDecodeError):
        pass
    old_duration = str(config.get('DURATION', '')).strip()
    if old_duration.isdigit() and int(old_duration) >= 1000:
        config['DURATION'] = str(int(old_duration) // 1000)
    return config


def tournament_list(values: dict) -> list[dict[str, str]]:
    entries = values.get('TOURNAMENTS')
    if not isinstance(entries, list):
        return []
    return [{part: str(entry.get(part, '') or '').strip() for part in ('name', 'id')}
            for entry in entries if isinstance(entry, dict)]


def build_tournament_options(values: dict) -> dict[str, str]:
    return {item['id']: item['name'] or item['id']
            for item in tournament_list(values) if item['id']}


def resolve_tournament(value, old_options: dict[str, str], new_options: dict[str, str]) -> str | None:
    value = '' if value is None else str(value)
    if value in new_options:
        return value
    new_keys, old_keys = list(new_options), list(old_options)
    if value in old_keys and len(old_keys) == len(new_keys):
        return new_keys[old_keys.index(value)]
    return new_keys[0] if new_keys else None


def atomic_write_json(path: Path, data: dict) -> None:
    path = path.resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=f'.{path.name}.', suffix='.tmp',
                                     dir=str(path.parent), text=True)
    temp_path = Path(temp_name)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as stream:
            json.dump(data, stream, ensure_ascii=False, indent=4)
            stream.write('\n')
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_path, path)
    except Exception:
        try:
            temp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def update_config_file(path: Path, defaults: dict, legacy_keys, updates: dict, lock) -> str | None:
    with lock:
        config = dict(defaults)
        try:
            with open(path, 'r', encoding='utf-8') as stream:
                config.update(migrate_tournaments(json.load(stream), legacy_keys, defaults))
        except FileNotFoundError:
            pass
        except json.JSONDecodeError as exc:
            return f'config.json is invalid ({exc})'
        config.update(updates)
        try:
            atomic_write_json(path, config)
        except (OSError, TypeError, ValueError) as exc:
            return str(exc)
    return None


def switch_numbers(values: dict, key: str) -> set[int]:
    stored = values.get(key)
    if not isinstance(stored, (list, tuple, set)):
        return set()
    return {int(value) for value in stored if str(value).isascii() and str(value).isdecimal()}


def remember_switch(path: Path, key: str, number: int, on: bool,
                    defaults: dict, legacy_keys, lock) -> str | None:
    # Keep both the read and the merged write inside the shared RLock so
    # concurrent settings/switch changes cannot overwrite each other.
    with lock:
        try:
            with open(path, 'r', encoding='utf-8') as stream:
                current = json.load(stream).get(key, [])
        except FileNotFoundError:
            current = defaults.get(key, [])
        except (OSError, json.JSONDecodeError) as exc:
            return str(exc)
        numbers = switch_numbers({key: current}, key)
        updated = sorted(numbers | {number} if on else numbers - {number})
        if current == updated:
            return None  # restore/stop of an already saved state needs no write
        return update_config_file(path, defaults, legacy_keys, {key: updated}, lock)
